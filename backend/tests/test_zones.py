"""
backend/tests/test_zones.py

Тесты для сервиса зон головы (app/services/zones.py) и таблицы head_zones.

Критерий готовности:
  На синтетической голове 6 зон не пересекаются и покрывают поверхность выше уровня сечения.
"""

import numpy as np
import trimesh

from app.core.clinical_defaults import (
    DEFAULT_ZONE_SLICE_Z_MM,
    DEFAULT_ZONE_VERTEX_Z_MM,
    ZONE_COLOR_FOREHEAD,
    ZONE_COLOR_OCCIPUT_LEFT,
    ZONE_COLOR_OCCIPUT_RIGHT,
    ZONE_COLOR_TEMPLE_LEFT,
    ZONE_COLOR_TEMPLE_RIGHT,
    ZONE_COLOR_VERTEX,
    ZONE_NAME_FOREHEAD,
    ZONE_NAME_OCCIPUT_LEFT,
    ZONE_NAME_OCCIPUT_RIGHT,
    ZONE_NAME_TEMPLE_LEFT,
    ZONE_NAME_TEMPLE_RIGHT,
    ZONE_NAME_VERTEX,
)
from app.services.head_frame import build_head_frame, to_head_frame
from app.services.zones import (
    default_zones,
    get_zones_for_project,
    save_default_zones_for_project,
    zone_mask,
)


def _make_synthetic_head(
    width: float = 120.0,
    length: float = 150.0,
    height_semi: float = 65.0,
    z_center: float = 30.0,
    subdivisions: int = 4,
) -> tuple[trimesh.Trimesh, list[float], list[float], list[float]]:
    """
    Создаёт синтетическую эллипсоидную голову младенца.
    Ориентиры:
      - nasion: [0, length/2, 0] (нос)
      - tragus_left: [-width/2, 0, 0] (левый козелок)
      - tragus_right: [width/2, 0, 0] (правый козелок)
    """
    sphere = trimesh.creation.icosphere(subdivisions=subdivisions, radius=1.0)
    v = sphere.vertices.copy()
    v[:, 0] *= width / 2.0
    v[:, 1] *= length / 2.0
    v[:, 2] = v[:, 2] * height_semi + z_center
    mesh = trimesh.Trimesh(vertices=v, faces=sphere.faces, process=False)

    nasion = [0.0, length / 2.0, 0.0]
    tragus_left = [-width / 2.0, 0.0, 0.0]
    tragus_right = [width / 2.0, 0.0, 0.0]

    return mesh, nasion, tragus_left, tragus_right


# ─── КРИТЕРИАЛЬНЫЙ ТЕСТ: 6 ЗОН НЕ ПЕРЕСЕКАЮТСЯ И ПОКРЫВАЮТ ПОВЕРХНОСТЬ ВЫШЕ СЕЧЕНИЯ ───


def test_readiness_criterion_synthetic_head_zones_partition():
    """
    КЛЮЧЕВОЙ ТЕСТ ПО ТЗ:
    На синтетической голове 6 зон не пересекаются и покрывают поверхность выше уровня сечения.
    """
    mesh, nasion, tl, tr = _make_synthetic_head(subdivisions=4)
    origin, R = build_head_frame(nasion, tl, tr)

    slice_z = 20.0  # базовый уровень сечения
    vertex_z = 65.0  # граница темени

    zones = default_zones(frame=(origin, R), slice_z=slice_z, vertex_z=vertex_z)

    # 1. Ровно 6 зон
    assert len(zones) == 6
    names = [z["name"] for z in zones]
    expected_names = [
        ZONE_NAME_FOREHEAD,
        ZONE_NAME_OCCIPUT_LEFT,
        ZONE_NAME_OCCIPUT_RIGHT,
        ZONE_NAME_TEMPLE_LEFT,
        ZONE_NAME_TEMPLE_RIGHT,
        ZONE_NAME_VERTEX,
    ]
    assert set(names) == set(expected_names)

    # 2. Вычисляем маски для всех 6 зон
    masks = [zone_mask(mesh, z) for z in zones]

    # Координаты вершин в СК головы
    v_head = to_head_frame(mesh.vertices, origin, R)
    above_slice = v_head[:, 2] >= slice_z
    below_slice = v_head[:, 2] < slice_z

    # На синтетической голове должны быть вершины как выше, так и ниже сечения
    assert np.any(above_slice), "Должны быть вершины выше уровня сечения"
    assert np.any(below_slice), "Должны быть вершины ниже уровня сечения"

    # 3. ПРОВЕРКА 1: 6 зон НЕ ПЕРЕСЕКАЮТСЯ (попарное пересечение пусто)
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            intersection = np.sum(masks[i] & masks[j])
            assert intersection == 0, (
                f"Зоны '{zones[i]['name']}' и '{zones[j]['name']}' пересекаются! "
                f"Общих вершин: {intersection}"
            )

    # 4. ПРОВЕРКА 2: ПОКРЫВАЮТ ВСЮ ПОВЕРХНОСТЬ ВЫШЕ УРОВНЯ СЕЧЕНИЯ
    # Сумма масок по всем 6 зонам:
    sum_masks = np.sum(masks, axis=0)

    # Каждая вершина выше уровня сечения принадлежит РОВНО ОДНОЙ зоне
    assert np.all(sum_masks[above_slice] == 1), (
        "Не все вершины выше уровня сечения принадлежат ровно одной зоне! "
        f"Уникальные значения суммы: {np.unique(sum_masks[above_slice])}"
    )

    # Ни одна вершина ниже уровня сечения не принадлежит ни одной зоне
    assert np.all(sum_masks[below_slice] == 0), (
        "Вершины ниже уровня сечения не должны попадать в зоны! "
        f"Ошибочных вершин: {np.sum(sum_masks[below_slice] > 0)}"
    )

    # Объединение всех 6 масок идентично условию z >= slice_z
    union_mask = np.logical_or.reduce(masks)
    np.testing.assert_array_equal(union_mask, above_slice)


# ─── ТЕСТ: ИНВАРИАНТНОСТЬ К СМЕНЕ РАЗРЕШЕНИЯ MESH (subdivisions 3 vs 5) ────────


def test_mesh_resolution_invariance():
    """
    Проверяет, что зоны задаются областью в системе головы (не списками индексов),
    и корректно работают при смене разрешения сетки (ремешинг / сабдивижн).
    """
    mesh_low, nasion_l, tl_l, tr_l = _make_synthetic_head(subdivisions=3)  # 642 верш.
    mesh_high, nasion_h, tl_h, tr_h = _make_synthetic_head(
        subdivisions=5
    )  # 10242 верш.

    origin, R = build_head_frame(nasion_l, tl_l, tr_l)
    zones = default_zones(frame=(origin, R), slice_z=20.0, vertex_z=65.0)

    # На сетке с низким разрешением
    masks_low = [zone_mask(mesh_low, z) for z in zones]
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            assert np.sum(masks_low[i] & masks_low[j]) == 0
    v_low = to_head_frame(mesh_low.vertices, origin, R)
    assert np.all(np.sum(masks_low, axis=0)[v_low[:, 2] >= 20.0] == 1)

    # На сетке с высоким разрешением (те же самые объекты зон!)
    masks_high = [zone_mask(mesh_high, z) for z in zones]
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            assert np.sum(masks_high[i] & masks_high[j]) == 0
    v_high = to_head_frame(mesh_high.vertices, origin, R)
    assert np.all(np.sum(masks_high, axis=0)[v_high[:, 2] >= 20.0] == 1)


# ─── ТЕСТ: ИНВАРИАНТНОСТЬ К 3D-ПОВОРОТУ И СМЕЩЕНИЮ ──────────────────────────────


def test_rotation_invariance_in_world_space():
    """
    Проверяет, что зоны инвариантны к жёстким 3D-трансформациям скана в пространстве.
    """
    mesh, nasion, tl, tr = _make_synthetic_head(subdivisions=3)

    # Задаём произвольный 3D поворот на 40° вокруг Z и 25° вокруг X + сдвиг
    angle_z = np.radians(40.0)
    angle_x = np.radians(25.0)
    Rz = np.array(
        [
            [np.cos(angle_z), -np.sin(angle_z), 0],
            [np.sin(angle_z), np.cos(angle_z), 0],
            [0, 0, 1],
        ]
    )
    Rx = np.array(
        [
            [1, 0, 0],
            [0, np.cos(angle_x), -np.sin(angle_x)],
            [0, np.sin(angle_x), np.cos(angle_x)],
        ]
    )
    R_rot = Rz @ Rx
    shift = np.array([120.0, -85.0, 42.0])

    mesh_rot = mesh.copy()
    mesh_rot.vertices = (mesh.vertices @ R_rot.T) + shift

    nasion_rot = (np.array(nasion) @ R_rot.T) + shift
    tl_rot = (np.array(tl) @ R_rot.T) + shift
    tr_rot = (np.array(tr) @ R_rot.T) + shift

    origin_rot, R_head_rot = build_head_frame(nasion_rot, tl_rot, tr_rot)
    zones = default_zones(frame=(origin_rot, R_head_rot), slice_z=20.0, vertex_z=65.0)

    masks = [zone_mask(mesh_rot, z) for z in zones]

    # Не пересекаются
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            assert np.sum(masks[i] & masks[j]) == 0

    # Покрывают поверхность выше сечения в СК головы
    v_head = to_head_frame(mesh_rot.vertices, origin_rot, R_head_rot)
    above_slice = v_head[:, 2] >= 20.0
    sum_masks = np.sum(masks, axis=0)
    assert np.all(sum_masks[above_slice] == 1)
    assert np.all(sum_masks[~above_slice] == 0)


# ─── ТЕСТ: АНАТОМИЧЕСКАЯ ЛОКАЛИЗАЦИЯ КАЖДОЙ ЗОНЫ ────────────────────────────────


def test_individual_zone_anatomical_placement():
    """
    Проверяет анатомическую корректность расположения каждой из 6 зон.
    """
    mesh, nasion, tl, tr = _make_synthetic_head(subdivisions=4)
    origin, R = build_head_frame(nasion, tl, tr)
    zones_list = default_zones(frame=(origin, R), slice_z=20.0, vertex_z=65.0)
    zones = {z["name"]: z for z in zones_list}

    v_head = to_head_frame(mesh.vertices, origin, R)

    # 1. Лоб: Y > 0 (перед), |X| небольшой (вокруг носа)
    forehead_mask = zone_mask(mesh, zones[ZONE_NAME_FOREHEAD])
    assert np.any(forehead_mask)
    assert np.all(v_head[forehead_mask, 1] > 0)  # только спереди
    assert np.all(v_head[forehead_mask, 2] >= 20.0)
    assert np.all(v_head[forehead_mask, 2] < 65.0)

    # 2. Темя: Z >= 65.0 (купол черепа)
    vertex_mask = zone_mask(mesh, zones[ZONE_NAME_VERTEX])
    assert np.any(vertex_mask)
    assert np.all(v_head[vertex_mask, 2] >= 65.0)

    # 3. Висок левый: X < 0 (левая сторона)
    tl_mask = zone_mask(mesh, zones[ZONE_NAME_TEMPLE_LEFT])
    assert np.any(tl_mask)
    assert np.all(v_head[tl_mask, 0] < 0)

    # 4. Висок правый: X > 0 (правая сторона)
    tr_mask = zone_mask(mesh, zones[ZONE_NAME_TEMPLE_RIGHT])
    assert np.any(tr_mask)
    assert np.all(v_head[tr_mask, 0] > 0)

    # 5. Затылок левый: Y < 0 (сзади) и X <= 0 (слева)
    ol_mask = zone_mask(mesh, zones[ZONE_NAME_OCCIPUT_LEFT])
    assert np.any(ol_mask)
    assert np.all(v_head[ol_mask, 1] < 0)
    assert np.all(v_head[ol_mask, 0] <= 0)

    # 6. Затылок правый: Y < 0 (сзади) и X >= 0 (справа)
    or_mask = zone_mask(mesh, zones[ZONE_NAME_OCCIPUT_RIGHT])
    assert np.any(or_mask)
    assert np.all(v_head[or_mask, 1] < 0)
    assert np.all(v_head[or_mask, 0] >= 0)


# ─── ТЕСТ: СФЕРИЧЕСКАЯ ЗОНА (center_radius) ────────────────────────────────────


def test_center_radius_spherical_zone():
    """
    Проверяет задание зоны через центр и радиус (например, для локального пятна коррекции).
    """
    mesh, nasion, tl, tr = _make_synthetic_head(subdivisions=4)
    origin, R = build_head_frame(nasion, tl, tr)

    sphere_center = [0.0, 50.0, 40.0]
    sphere_radius = 25.0

    zone = {
        "name": "local_correction_spot",
        "type": "center_radius",
        "definition": {
            "center": sphere_center,
            "radius": sphere_radius,
            "frame": {"origin": origin.tolist(), "R": R.tolist()},
        },
    }

    mask = zone_mask(mesh, zone)
    assert np.any(mask)

    v_head = to_head_frame(mesh.vertices, origin, R)
    dist = np.linalg.norm(v_head - np.array(sphere_center), axis=1)

    assert np.all(dist[mask] <= sphere_radius)
    assert np.all(dist[~mask] > sphere_radius)


# ─── ТЕСТ: КЛИНИЧЕСКИЕ ЦВЕТА И ЗНАЧЕНИЯ ПО УМОЛЧАНИЮ ─────────────────────────


def test_clinical_defaults_used_by_default():
    """
    Проверяет, что без параметров default_zones() использует clinical_defaults.
    """
    zones = default_zones()
    assert len(zones) == 6

    color_by_name = {z["name"]: z["color"] for z in zones}
    assert color_by_name[ZONE_NAME_FOREHEAD] == ZONE_COLOR_FOREHEAD
    assert color_by_name[ZONE_NAME_OCCIPUT_LEFT] == ZONE_COLOR_OCCIPUT_LEFT
    assert color_by_name[ZONE_NAME_OCCIPUT_RIGHT] == ZONE_COLOR_OCCIPUT_RIGHT
    assert color_by_name[ZONE_NAME_TEMPLE_LEFT] == ZONE_COLOR_TEMPLE_LEFT
    assert color_by_name[ZONE_NAME_TEMPLE_RIGHT] == ZONE_COLOR_TEMPLE_RIGHT
    assert color_by_name[ZONE_NAME_VERTEX] == ZONE_COLOR_VERTEX

    # Высоты по умолчанию
    for z in zones:
        if z["name"] == ZONE_NAME_VERTEX:
            assert z["definition"]["z_min"] == DEFAULT_ZONE_VERTEX_Z_MM
            assert z["definition"]["z_max"] is None
        else:
            assert z["definition"]["z_min"] == DEFAULT_ZONE_SLICE_Z_MM
            assert z["definition"]["z_max"] == DEFAULT_ZONE_VERTEX_Z_MM


# ─── ТЕСТ: МЕТОДЫ РАБОТЫ С БАЗОЙ ДАННЫХ ───────────────────────────────────────


def test_database_service_methods():
    """
    get_zones_for_project и save_default_zones_for_project работают с зонами
    рабочей версии проекта (снимок версии, Q7); без ориентиров зоны не строятся.
    """
    import pytest

    from app.core.exceptions import ValidationError
    from tests.fake_supabase import FakeDb

    project_id = "22222222-2222-2222-2222-222222222222"
    version_id = "33333333-3333-3333-3333-333333333333"
    zone_row = {
        "id": "11111111-1111-1111-1111-111111111111",
        "project_id": project_id,
        "version_id": version_id,
        "name": ZONE_NAME_FOREHEAD,
        "type": "angular_sector",
        "definition": {"z_min": 20.0, "z_max": 65.0},
        "color": ZONE_COLOR_FOREHEAD,
        "created_at": "2026-10-27T12:00:00Z",
    }
    db = FakeDb(
        {
            "project_versions": [
                {
                    "id": version_id,
                    "project_id": project_id,
                    "created_at": "2026-10-27T11:00:00Z",
                }
            ],
            "head_zones": [zone_row],
            "head_landmarks": [],
        }
    )

    zones = get_zones_for_project(project_id, db=db)
    assert len(zones) == 1
    assert zones[0].name == ZONE_NAME_FOREHEAD
    assert str(zones[0].version_id) == version_id

    # Без ориентиров рабочей версии зоны не строятся (GEO-10).
    with pytest.raises(ValidationError):
        save_default_zones_for_project(project_id=project_id, frame=None, db=db)

    db.tables["head_landmarks"].rows.append(
        {
            "id": "44444444-4444-4444-4444-444444444444",
            "version_id": version_id,
            "nasion": [0.0, 75.0, 0.0],
            "tragus_left": [-60.0, 0.0, 0.0],
            "tragus_right": [60.0, 0.0, 0.0],
        }
    )
    saved = save_default_zones_for_project(project_id=project_id, frame=None, db=db)
    assert len(saved) == 6
    assert {str(z.version_id) for z in saved} == {version_id}
