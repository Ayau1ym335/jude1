"""
backend/app/services/zones.py

Сервис анатомических и терапевтических зон головы младенца.

Клиническая логика:
- Зоны головы (лоб, темя, виски Л/П, затылок Л/П) задаются аналитически
  в системе координат головы (head frame): углами азимута и высотой,
  либо центром и радиусом (сферические зоны).
- Зоны НЕ хранят индексы вершин mesh. Это гарантирует сохранение
  разметки при смене разрешения сетки (ремешинг, сглаживание, сабдивижн).
- Система координат головы (head frame):
    origin: середина между козелками (tragus_left, tragus_right)
    ex (X): вправо (от левого козелка к правому)
    ey (Y): вперёд (к носу/насиону)
    ez (Z): вверх (к темени/куполу черепа)
- Азимут phi = atan2(x, y) в градусах [-180, 180]:
    0° = нос (anterior, Y > 0)
    +90° = правая сторона (X > 0)
    ±180° = затылок (posterior, Y < 0)
    -90° = левая сторона (X < 0)
"""

from typing import Any, Optional
from uuid import UUID

import numpy as np
import trimesh
from numpy.typing import NDArray

from app.core.clinical_defaults import (
    DEFAULT_ZONE_SLICE_Z_MM,
    DEFAULT_ZONE_VERTEX_Z_MM,
    ZONE_COLOR_FOREHEAD,
    ZONE_COLOR_OCCIPUT_LEFT,
    ZONE_COLOR_OCCIPUT_RIGHT,
    ZONE_COLOR_TEMPLE_LEFT,
    ZONE_COLOR_TEMPLE_RIGHT,
    ZONE_COLOR_VERTEX,
    ZONE_FOREHEAD_ANGLE_MAX_DEG,
    ZONE_FOREHEAD_ANGLE_MIN_DEG,
    ZONE_LABELS_RU,
    ZONE_NAME_FOREHEAD,
    ZONE_NAME_OCCIPUT_LEFT,
    ZONE_NAME_OCCIPUT_RIGHT,
    ZONE_NAME_TEMPLE_LEFT,
    ZONE_NAME_TEMPLE_RIGHT,
    ZONE_NAME_VERTEX,
    ZONE_OCCIPUT_LEFT_ANGLE_MAX_DEG,
    ZONE_OCCIPUT_LEFT_ANGLE_MIN_DEG,
    ZONE_OCCIPUT_RIGHT_ANGLE_MAX_DEG,
    ZONE_OCCIPUT_RIGHT_ANGLE_MIN_DEG,
    ZONE_TEMPLE_LEFT_ANGLE_MAX_DEG,
    ZONE_TEMPLE_LEFT_ANGLE_MIN_DEG,
    ZONE_TEMPLE_RIGHT_ANGLE_MAX_DEG,
    ZONE_TEMPLE_RIGHT_ANGLE_MIN_DEG,
)
from app.core.database import get_supabase
from app.core.exceptions import ValidationError
from app.schemas.zone import HeadZoneRead
from app.services.head_frame import build_head_frame, to_head_frame
from app.services.versioning import get_version_landmarks, get_working_version

__all__ = [
    "default_zones",
    "zone_mask",
    "get_zones_for_project",
    "save_default_zones_for_project",
]


def _parse_frame(
    frame: Any,
) -> tuple[np.ndarray, np.ndarray, dict[str, list[list[float]] | list[float]]]:
    """
    Приводит входной frame к (origin, R) и dict для сериализации в JSON.

    Поддерживает:
      - tuple (origin, R)
      - dict {"origin": [...], "R": [[...], ...]}
      - dict ориентиров {"nasion": [...], "tragus_left": [...], "tragus_right": [...]}
      - None (единичная система координат: origin=[0,0,0], R=np.eye(3))
    """
    if frame is None:
        origin = np.zeros(3, dtype=float)
        R = np.eye(3, dtype=float)
    elif isinstance(frame, tuple) and len(frame) == 2:
        origin = np.asarray(frame[0], dtype=float)
        R = np.asarray(frame[1], dtype=float)
    elif isinstance(frame, dict):
        if "origin" in frame and "R" in frame:
            origin = np.asarray(frame["origin"], dtype=float)
            R = np.asarray(frame["R"], dtype=float)
        elif "nasion" in frame and "tragus_left" in frame and "tragus_right" in frame:
            origin, R = build_head_frame(
                frame["nasion"],
                frame["tragus_left"],
                frame["tragus_right"],
            )
        else:
            raise ValidationError(
                "Словарь frame должен содержать ключи ('origin', 'R') "
                "либо ориентиры ('nasion', 'tragus_left', 'tragus_right')."
            )
    elif hasattr(frame, "origin") and hasattr(frame, "R"):
        origin = np.asarray(frame.origin, dtype=float)
        R = np.asarray(frame.R, dtype=float)
    else:
        raise ValidationError(f"Неподдерживаемый формат frame: {type(frame).__name__}")

    if origin.shape != (3,):
        raise ValidationError(
            f"origin должен иметь форму (3,), получено {origin.shape}"
        )
    if R.shape != (3, 3):
        raise ValidationError(
            f"Матрица R должна иметь форму (3, 3), получено {R.shape}"
        )

    frame_dict = {
        "origin": origin.tolist(),
        "R": R.tolist(),
    }
    return origin, R, frame_dict


def default_zones(
    frame: Any = None,
    slice_z: Optional[float] = None,
    vertex_z: Optional[float] = None,
) -> list[dict[str, Any]]:
    """
    Строит 6 клинических зон головы младенца:
      1. Лоб (forehead)
      2. Затылок левый (occiput_left)
      3. Затылок правый (occiput_right)
      4. Висок левый (temple_left)
      5. Висок правый (temple_right)
      6. Темя (vertex)

    Все параметры берутся из clinical_defaults.py, если не переданы явно.
    Зоны не привязаны к номерам вершин, а задаются непрерывными секторами
    в системе координат головы.

    Args:
        frame: СК головы (tuple (origin, R), dict, ориентиры или None).
        slice_z: базовый уровень сечения (мм, по умолчанию DEFAULT_ZONE_SLICE_Z_MM).
        vertex_z: уровень перехода в теменную зону (мм, по умолчанию DEFAULT_ZONE_VERTEX_Z_MM).

    Returns:
        Список из 6 словарей зон, готовых к сохранению в таблицу head_zones.
    """
    _, _, frame_dict = _parse_frame(frame)

    z_base = DEFAULT_ZONE_SLICE_Z_MM if slice_z is None else float(slice_z)
    z_top = DEFAULT_ZONE_VERTEX_Z_MM if vertex_z is None else float(vertex_z)

    if z_top <= z_base:
        raise ValidationError(
            f"Уровень темени vertex_z ({z_top}) должен быть выше уровня сечения slice_z ({z_base})."
        )

    zones: list[dict[str, Any]] = [
        # 1. Лоб
        {
            "name": ZONE_NAME_FOREHEAD,
            "type": "angular_sector",
            "color": ZONE_COLOR_FOREHEAD,
            "definition": {
                "label": ZONE_LABELS_RU[ZONE_NAME_FOREHEAD],
                "name_ru": ZONE_LABELS_RU[ZONE_NAME_FOREHEAD],
                "angle_min_deg": ZONE_FOREHEAD_ANGLE_MIN_DEG,
                "angle_max_deg": ZONE_FOREHEAD_ANGLE_MAX_DEG,
                "z_min": z_base,
                "z_max": z_top,
                "frame": frame_dict,
            },
        },
        # 2. Затылок левый
        {
            "name": ZONE_NAME_OCCIPUT_LEFT,
            "type": "angular_sector",
            "color": ZONE_COLOR_OCCIPUT_LEFT,
            "definition": {
                "label": ZONE_LABELS_RU[ZONE_NAME_OCCIPUT_LEFT],
                "name_ru": ZONE_LABELS_RU[ZONE_NAME_OCCIPUT_LEFT],
                "angle_min_deg": ZONE_OCCIPUT_LEFT_ANGLE_MIN_DEG,
                "angle_max_deg": ZONE_OCCIPUT_LEFT_ANGLE_MAX_DEG,
                "z_min": z_base,
                "z_max": z_top,
                "frame": frame_dict,
            },
        },
        # 3. Затылок правый
        {
            "name": ZONE_NAME_OCCIPUT_RIGHT,
            "type": "angular_sector",
            "color": ZONE_COLOR_OCCIPUT_RIGHT,
            "definition": {
                "label": ZONE_LABELS_RU[ZONE_NAME_OCCIPUT_RIGHT],
                "name_ru": ZONE_LABELS_RU[ZONE_NAME_OCCIPUT_RIGHT],
                "angle_min_deg": ZONE_OCCIPUT_RIGHT_ANGLE_MIN_DEG,
                "angle_max_deg": ZONE_OCCIPUT_RIGHT_ANGLE_MAX_DEG,
                "z_min": z_base,
                "z_max": z_top,
                "frame": frame_dict,
            },
        },
        # 4. Висок левый
        {
            "name": ZONE_NAME_TEMPLE_LEFT,
            "type": "angular_sector",
            "color": ZONE_COLOR_TEMPLE_LEFT,
            "definition": {
                "label": ZONE_LABELS_RU[ZONE_NAME_TEMPLE_LEFT],
                "name_ru": ZONE_LABELS_RU[ZONE_NAME_TEMPLE_LEFT],
                "angle_min_deg": ZONE_TEMPLE_LEFT_ANGLE_MIN_DEG,
                "angle_max_deg": ZONE_TEMPLE_LEFT_ANGLE_MAX_DEG,
                "z_min": z_base,
                "z_max": z_top,
                "frame": frame_dict,
            },
        },
        # 5. Висок правый
        {
            "name": ZONE_NAME_TEMPLE_RIGHT,
            "type": "angular_sector",
            "color": ZONE_COLOR_TEMPLE_RIGHT,
            "definition": {
                "label": ZONE_LABELS_RU[ZONE_NAME_TEMPLE_RIGHT],
                "name_ru": ZONE_LABELS_RU[ZONE_NAME_TEMPLE_RIGHT],
                "angle_min_deg": ZONE_TEMPLE_RIGHT_ANGLE_MIN_DEG,
                "angle_max_deg": ZONE_TEMPLE_RIGHT_ANGLE_MAX_DEG,
                "z_min": z_base,
                "z_max": z_top,
                "frame": frame_dict,
            },
        },
        # 6. Темя (купол выше z_top)
        {
            "name": ZONE_NAME_VERTEX,
            "type": "cap",
            "color": ZONE_COLOR_VERTEX,
            "definition": {
                "label": ZONE_LABELS_RU[ZONE_NAME_VERTEX],
                "name_ru": ZONE_LABELS_RU[ZONE_NAME_VERTEX],
                "angle_min_deg": -180.0,
                "angle_max_deg": 180.0,
                "z_min": z_top,
                "z_max": None,
                "frame": frame_dict,
            },
        },
    ]

    return zones


def _is_angle_in_interval(phi: np.ndarray, a: float, b: float) -> np.ndarray:
    """
    Проверяет принадлежность угла phi (в градусах [-180, 180]) интервалу.

    Для стандартных смежных секторов полуоткрытый интервал [a, b).
    Если b == 180.0 (замыкающая граница правого затылка), включает правую границу <= 180.0.
    Поддерживает переход через ±180° при a > b.
    """
    if a <= b:
        if np.isclose(b, 180.0) or b >= 180.0:
            return (phi >= a) & (phi <= b)
        return (phi >= a) & (phi < b)
    else:
        # Переход через 180°: сектор охватывает [a, 180] U [-180, b)
        return (phi >= a) | (phi < b)


def zone_mask(
    mesh: Any,
    zone: Any,
    frame: Any = None,
) -> NDArray[np.bool_]:
    """
    Вычисляет булеву маску вершин mesh, принадлежащих зоне.

    Инвариантен к разрешению сетки:
      Для каждой вершины mesh вычисляются координаты в системе головы (head frame),
      после чего проверяются аналитические границы зоны (углы и высота, либо центр и радиус).

    Args:
        mesh: trimesh.Trimesh, либо массив вершин shape (N, 3), либо объект с атрибутом .vertices.
        zone: словарь зоны (из default_zones / head_zones) или Pydantic-модель HeadZoneRead.
        frame: опциональная СК головы (tuple (origin, R), dict или None).
               Если передан, переопределяет СК из определения зоны.

    Returns:
        NDArray[np.bool_] формы (N,), где True означает принадлежность вершины зоне.
    """
    # 1. Извлечь вершины
    if isinstance(mesh, trimesh.Trimesh):
        vertices = np.asarray(mesh.vertices, dtype=float)
    elif hasattr(mesh, "vertices"):
        vertices = np.asarray(mesh.vertices, dtype=float)
    else:
        vertices = np.asarray(mesh, dtype=float)

    if vertices.ndim != 2 or vertices.shape[1] != 3:
        raise ValidationError(
            f"Вершины должны иметь форму (N, 3), получено {vertices.shape}"
        )

    num_vertices = len(vertices)
    if num_vertices == 0:
        return np.zeros(0, dtype=bool)

    # 2. Извлечь тип и определение зоны
    if hasattr(zone, "model_dump"):
        zone_dict = zone.model_dump()
    elif isinstance(zone, dict):
        zone_dict = zone
    else:
        raise ValidationError(f"Неподдерживаемый тип zone: {type(zone).__name__}")

    zone_type = str(zone_dict.get("type", "angular_sector")).lower()
    definition = zone_dict.get("definition", {})
    if not isinstance(definition, dict):
        raise ValidationError("Поле definition зоны должно быть словарём (JSON).")

    # 3. Определить систему координат головы
    target_frame = frame
    if target_frame is None:
        target_frame = definition.get("frame") or zone_dict.get("frame")

    if target_frame is not None:
        origin, R, _ = _parse_frame(target_frame)
        v_head = to_head_frame(vertices, origin, R)
    else:
        # СК не задана — предполагается, что вершины уже в СК головы
        v_head = vertices

    x = v_head[:, 0]
    y = v_head[:, 1]
    z = v_head[:, 2]

    # 4. Проверка условий в зависимости от типа зоны
    if zone_type in ("center_radius", "sphere"):
        # Сферическая область: центр и радиус
        center_raw = definition.get("center")
        radius_raw = definition.get("radius")
        if center_raw is None or radius_raw is None:
            raise ValidationError(
                "Зона типа 'center_radius' требует задания полей 'center' и 'radius'."
            )
        center = np.asarray(center_raw, dtype=float)
        radius = float(radius_raw)
        diff = v_head - center
        dist = np.linalg.norm(diff, axis=1)
        return dist <= radius

    # Для угловых секторов и шапок: проверка высоты Z
    z_min = definition.get("z_min")
    z_max = definition.get("z_max")

    z_mask = np.ones(num_vertices, dtype=bool)
    if z_min is not None:
        z_mask &= z >= float(z_min)
    if z_max is not None:
        z_mask &= z < float(z_max)

    if zone_type == "cap":
        # Темя / шапка: ограничивается высотой Z (на 360 градусов)
        return z_mask

    # Угловой сектор (angular_sector / cylindrical)
    angle_min = definition.get("angle_min_deg")
    angle_max = definition.get("angle_max_deg")

    if angle_min is None or angle_max is None:
        # Если углы не заданы, действует только фильтр по высоте
        return z_mask

    # Азимут phi = rad2deg(atan2(x, y)) в градусах [-180, 180]
    # x: право (+), лево (-)
    # y: перед/нос (+), зад/затылок (-)
    phi = np.rad2deg(np.arctan2(x, y))

    angle_mask = _is_angle_in_interval(phi, float(angle_min), float(angle_max))
    return z_mask & angle_mask


def get_zones_for_project(
    project_id: UUID | str,
    db: Any = None,
) -> list[HeadZoneRead]:
    """
    Возвращает зоны рабочей версии проекта (снимок версии, Q7).
    """
    client = db if db is not None else get_supabase()
    working = get_working_version(str(project_id), db=client)
    if not working:
        return []

    res = (
        client.table("head_zones")
        .select("*")
        .eq("version_id", working["id"])
        .order("created_at")
        .execute()
    )

    rows = getattr(res, "data", []) or []
    return [HeadZoneRead.model_validate(row) for row in rows]


def save_default_zones_for_project(
    project_id: UUID | str,
    frame: Any = None,
    slice_z: Optional[float] = None,
    vertex_z: Optional[float] = None,
    db: Any = None,
) -> list[HeadZoneRead]:
    """
    Создаёт и сохраняет в БД 6 зон по умолчанию для рабочей версии проекта.

    Если frame не передан, СК головы строится по ориентирам рабочей версии.
    Без ориентиров зоны не создаются (ValidationError): иначе они были бы
    сохранены в единичной СК скана с анатомическими подписями (GEO-10).
    """
    client = db if db is not None else get_supabase()
    proj_id_str = str(project_id)

    working = get_working_version(proj_id_str, db=client)
    if not working:
        raise ValidationError(f"У проекта {proj_id_str} нет версий.")
    version_id = working["id"]

    # 1. Если frame не передан — СК по ориентирам рабочей версии
    if frame is None:
        lm_data = get_version_landmarks(version_id, db=client)
        if not (
            isinstance(lm_data, dict)
            and isinstance(lm_data.get("nasion"), (list, tuple, np.ndarray))
            and isinstance(lm_data.get("tragus_left"), (list, tuple, np.ndarray))
            and isinstance(lm_data.get("tragus_right"), (list, tuple, np.ndarray))
        ):
            raise ValidationError(
                "Для построения зон расставьте ориентиры (насион и козелки) "
                "в рабочей версии проекта."
            )
        frame = build_head_frame(
            lm_data["nasion"],
            lm_data["tragus_left"],
            lm_data["tragus_right"],
        )

    # 2. Сгенерировать 6 зон
    zones_data = default_zones(frame=frame, slice_z=slice_z, vertex_z=vertex_z)

    # 3. Заменить зоны рабочей версии (зоны прошлых версий — история, не трогаем)
    client.table("head_zones").delete().eq("version_id", version_id).execute()

    insert_payload = [
        {
            "project_id": proj_id_str,
            "version_id": version_id,
            "name": z["name"],
            "type": z["type"],
            "definition": z["definition"],
            "color": z["color"],
        }
        for z in zones_data
    ]

    insert_res = client.table("head_zones").insert(insert_payload).execute()
    rows = getattr(insert_res, "data", []) or []
    return [HeadZoneRead.model_validate(row) for row in rows]
