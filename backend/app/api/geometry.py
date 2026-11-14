"""
Geometry эндпоинты — геодезические кривые и локальная коррекция объёма шлема.

POST /geometry/geodesic-curve    — построение геодезической кривой по поверхности
    скана через произвольное число опорных 3D-точек.
    Используется для trim-линий шлема: вырезы под уши, передний проём, нижний край.
POST /geometry/apply-smoothing   — локальная коррекция объёма в зоне клика:
    «добавить объём» (зазор для роста) или «убрать объём» (выравнивание выступа).
    Сохраняет результат как новую версию проекта.

Примечание: эндпоинт apply-inversion удалён — для шлемов голову сканируют
напрямую, инверсия слепка не требуется.
"""

import asyncio
import functools
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
import numpy as np
from pydantic import BaseModel, Field
from supabase import Client

from app.core.clinical_defaults import (
    ASYMMETRY_THRESHOLD_MM,
    DEFAULT_STEP_MM,
    DEFAULT_Z_MAX_MM,
    DEFAULT_Z_MIN_MM,
)
from app.core.auth import CurrentUser, get_current_user, get_user_db, require_clinic
from app.core.config import get_settings
from app.services.asymmetry import compute_asymmetry_for_viewer
from app.services.clinic_protocol import get_protocol
from app.services.geodesic_curve import (
    compute_geodesic_curve_through_points,
    find_nearest_vertex_index,
)
from app.services.head_metrics import compute_head_metrics
from app.services.local_smoothing import apply_local_laplacian_smoothing
from app.services.landmark import landmarks_for_calculation
from app.services.mesh_loader import load_mesh_from_url, load_version_mesh
from app.services.versioning import save_mesh_as_new_version
from app.services.workflow import record_asymmetry
from app.services.units import (
    SCALE_FACTOR,
    ScanUnits,
    convert_mesh_to_mm,
    detect_units,
)


router = APIRouter(
    prefix="/geometry",
    tags=["geometry"],
    dependencies=[Depends(get_current_user)],
)


def _load_mesh(scan_id: str, version_id: str | None, db: Client, process: bool = True):
    """
    Mesh для операции: версия проекта, если задана (GEO-04), иначе исходный скан.
    Обе ветки ищут запись через клиент пользователя (RLS).
    """
    if version_id:
        return load_version_mesh(version_id, db=db, process=process)
    return load_mesh_from_url(scan_id, db=db, process=process)


VERSION_ID_DESCRIPTION = (
    "UUID версии проекта. Если задан, операция выполняется на mesh этой версии "
    "(рабочая модель), иначе — на исходном скане."
)


class GeodesicCurveRequest(BaseModel):
    scan_id: str
    click_points: list[list[float]]
    version_id: str | None = Field(default=None, description=VERSION_ID_DESCRIPTION)


@router.post("/geodesic-curve")
async def geodesic_curve_endpoint(
    request: GeodesicCurveRequest, db: Client = Depends(get_user_db)
):
    """
    Строит геодезическую кривую по поверхности скана через опорные 3D-точки.

    Используется для разметки trim-линий шлема: вырезы под уши, передний проём, нижний край.

    - scan_id: UUID скана (из таблицы scans).
    - click_points: список точек [[x,y,z], ...], минимум 2.

    Возвращает {"curve_points": [[x,y,z], ...]} — координаты кривой на поверхности.

    Вычисление выполняется в thread pool (не блокирует event loop) с таймаутом
    settings.geodesic_timeout_sec секунд (по умолчанию 25). При превышении — HTTP 504.
    (docs/blockers.md GEO-001)
    """
    if len(request.click_points) < 2:
        raise HTTPException(
            status_code=422,
            detail="Необходимо минимум 2 опорные точки.",
        )

    try:
        mesh = _load_mesh(request.scan_id, request.version_id, db)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки mesh: {str(e)}")

    vertex_indices = [find_nearest_vertex_index(mesh, p) for p in request.click_points]

    timeout_sec = get_settings().geodesic_timeout_sec
    loop = asyncio.get_running_loop()
    compute_fn = functools.partial(
        compute_geodesic_curve_through_points, mesh, vertex_indices
    )
    try:
        curve_points = await asyncio.wait_for(
            loop.run_in_executor(None, compute_fn),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail=(
                f"Вычисление геодезической кривой превысило {timeout_sec:.0f} с. "
                "Скан слишком большой — используйте упрощённый mesh "
                "(trimesh.simplify_quadric_decimation до ~50k граней). "
                "Подробнее: docs/blockers.md GEO-001."
            ),
        )
    except Exception as e:
        raise HTTPException(
            status_code=422,
            detail=f"Не удалось построить кривую: {str(e)}",
        )

    return {"curve_points": curve_points.tolist()}


# ─── POST /geometry/apply-smoothing ──────────────────────────────────────────


class SmoothingRequest(BaseModel):
    scan_id: str
    version_id: str
    center_point: list[float]  # [x, y, z] — 3D-координаты клика
    radius: float = 15.0  # радиус зоны (мм). инженерный ориентир, не провалидирован
    intensity: float = 0.5  # сила коррекции: 0 = нет, 1 = максимум
    iterations: int = 3  # число итераций Laplacian


@router.post("/apply-smoothing")
async def apply_smoothing_endpoint(
    request: SmoothingRequest, db: Client = Depends(get_user_db)
):
    """
    Применяет локальную коррекцию объёма шлема в зоне вокруг указанной 3D-точки,
    затем сохраняет результат как новую версию проекта.

    Логика шлема:
    - В плоских зонах (недостаточный зазор для роста) — добавляем объём (сглаживание
      выравнивает наружу, увеличивая внутренний зазор).
    - В выступающих зонах (высокое давление) — убираем объём (сглаживание
      приближает поверхность к оси).

    Параметры:
    - scan_id:      UUID скана (из таблицы scans)
    - version_id:   UUID родительской версии (parent_version_id)
    - center_point: [x, y, z] — точка центра зоны коррекции
    - radius:       радиус зоны (мм). 15 мм — инженерный ориентир, не провалидирован
    - intensity:    сила коррекции [0, 1]
    - iterations:   число итераций

    Возвращает:
        {"new_mesh_url": str, "center_vertex_idx": int, "vertices_moved": int}
    """
    if len(request.center_point) != 3:
        raise HTTPException(
            status_code=422,
            detail="center_point должен содержать ровно 3 элемента [x, y, z].",
        )
    if not (0.0 < request.radius <= 200.0):
        raise HTTPException(
            status_code=422,
            detail="radius должен быть в диапазоне (0, 200] мм.",
        )

    # 1. Загрузить mesh родительской версии: правки накапливаются (GEO-04)
    try:
        mesh = load_version_mesh(request.version_id, db=db)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки mesh: {exc}")

    # 2. Найти ближайшую вершину (find_nearest_vertex_index из geodesic_curve.py)
    center_vertex_idx = find_nearest_vertex_index(mesh, request.center_point)

    # 3. Сгладить локально
    try:
        smoothed_mesh = apply_local_laplacian_smoothing(
            mesh,
            center_vertex_idx=center_vertex_idx,
            radius=request.radius,
            intensity=request.intensity,
            iterations=request.iterations,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Не удалось применить сглаживание: {exc}",
        )

    # 4. Сохранить как новую версию
    # Анализ смещения для метаданных ответа
    diff = np.linalg.norm(smoothed_mesh.vertices - mesh.vertices, axis=1)
    vertices_moved = int((diff > 1e-6).sum())

    try:
        new_mesh_url = save_mesh_as_new_version(
            smoothed_mesh,
            parent_version_id=request.version_id,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except NotImplementedError as exc:
        raise HTTPException(
            status_code=501,
            detail=f"save_mesh_as_new_version не реализована: {exc}",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Ошибка сохранения версии: {exc}",
        )

    return {
        "new_mesh_url": new_mesh_url,
        "center_vertex_idx": center_vertex_idx,
        "vertices_moved": vertices_moved,
    }


# ─── POST /geometry/asymmetry-map ────────────────────────────────────────────


class AsymmetryRequest(BaseModel):
    scan_id: str
    version_id: str | None = Field(default=None, description=VERSION_ID_DESCRIPTION)
    threshold_mm: float = (
        ASYMMETRY_THRESHOLD_MM  # порог «клинически значимой» асимметрии
    )


@router.post("/asymmetry-map")
async def asymmetry_map_endpoint(
    request: AsymmetryRequest, db: Client = Depends(get_user_db)
):
    """
    Вычисляет карту асимметрии головы — подписанное расстояние (мм) до
    зеркально отражённой поверхности для каждой вершины скана.

    Требует заранее сохранённых анатомических ориентиров (PUT /scans/{id}/landmarks).
    Если метки не найдены, возвращает HTTP 422 с понятным сообщением.

    Тело запроса:
      - scan_id:       UUID скана.
      - threshold_mm:  порог значимой асимметрии (мм). По умолчанию 3 мм.
                       Уточнить у клиники перед клиническим использованием.

    Ответ:
      - values:                 list[float]  — подписанное расстояние (мм) в раскладке
                                               вершин viewer: STL/OBJ — по углу грани,
                                               PLY — по вершине файла (см. value_layout).
      - min, max:               float        — диапазон подписанных значений.
      - mean_abs:               float        — средняя абсолютная асимметрия.
      - percent_over_threshold: float        — % вершин с |δ| > threshold_mm.
      - threshold_mm:           float        — использованный порог.
      - vertex_count:           int          — число значений (= вершин в viewer).
      - value_layout:           str          — "per_face_corner" | "per_vertex".
    """
    # 1. Загрузить ориентиры из БД (через RLS: чужой скан = «не найдены»)
    lm = landmarks_for_calculation(db, request.scan_id, request.version_id)

    if lm is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Анатомические ориентиры для скана {request.scan_id} не найдены. "
                "Расставьте метки (насион, левый и правый козелок) через "
                "PUT /scans/{id}/landmarks перед вычислением карты асимметрии."
            ),
        )

    nasion: list[float] = lm["nasion"]
    tragus_left: list[float] = lm["tragus_left"]
    tragus_right: list[float] = lm["tragus_right"]

    # 2. Загрузить mesh без обработки: вершины в порядке файла, как во viewer
    try:
        mesh = _load_mesh(request.scan_id, request.version_id, db, process=False)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки mesh: {exc}")

    # 3. Вычислить карту асимметрии
    try:
        result = compute_asymmetry_for_viewer(
            raw_mesh=mesh,
            nasion=nasion,
            tragus_left=tragus_left,
            tragus_right=tragus_right,
            threshold_mm=request.threshold_mm,
        )
    except ValueError as exc:
        # build_head_frame бросает ValueError при коллинеарных точках
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Ошибка вычисления асимметрии: {exc}"
        )

    result["vertex_count"] = len(result["values"])

    # Факт для шага «Коррекция» записывает сервер, а не клиент (BL-01/02).
    if request.version_id:
        try:
            record_asymmetry(request.version_id, db=db)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Карта рассчитана, но не удалось сохранить состояние проекта: {exc}",
            )
    return result


# ─── POST /geometry/head-metrics ─────────────────────────────────────────────


class HeadMetricsRequest(BaseModel):
    scan_id: str
    version_id: str | None = Field(default=None, description=VERSION_ID_DESCRIPTION)
    h_slice: float | None = None
    z_min: float = DEFAULT_Z_MIN_MM
    z_max: float = DEFAULT_Z_MAX_MM
    step: float = DEFAULT_STEP_MM
    # None — из протокола клиники (Q3), как при сохранении измерения
    diag_angle_deg: float | None = None
    cvai_denominator: Literal["max", "min"] | None = Field(
        default=None,
        description="Знаменатель CVAI: max (CHOA) или min; по умолчанию — из протокола клиники.",
    )


class DiagPoints(BaseModel):
    center: list[float]
    diag_a: list[list[float]]
    diag_b: list[list[float]]


class HeadMetricsResponse(BaseModel):
    slice_height_mm: float
    width_mm: float
    length_mm: float
    cephalic_index: float
    circumference_mm: float
    diag_a_mm: float
    diag_b_mm: float
    diag_a_label: str
    diag_b_label: str
    diag_angle_deg: float
    cva_mm: float
    cvai_percent: float
    cvai_denominator: str
    algorithm_version: str
    longer_diagonal: str
    shorter_diagonal: str
    asymmetry_direction: str
    diag_points: DiagPoints
    contour: list[list[float]]


@router.post("/head-metrics", response_model=HeadMetricsResponse)
async def head_metrics_endpoint(
    request: HeadMetricsRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
):
    """
    Вычисляет метрики поперечного сечения головы на уровне h_slice:
      - slice_height_mm: уровень горизонтального сечения z (мм)
      - width_mm:        ширина головы (влево-вправо вдоль оси X, мм)
      - length_mm:       длина головы (вперёд-назад вдоль оси Y, мм)
      - cephalic_index:  цефалический индекс CI = (ширина / длина) * 100 %
      - circumference_mm: окружность головы (периметр контура, мм)
      - diag_a_mm, diag_b_mm: длины диагоналей под углом ±diag_angle от оси Y (мм)
      - cva_mm:          разница диагоналей |A - B| (CVA, мм)
      - cvai_percent:    индекс асимметрии свода черепа |A - B| / min(A, B) * 100 (CVAI, %)
      - longer_diagonal, shorter_diagonal: более длинная и короткая диагональ
      - asymmetry_direction: клинически понятное направление асимметрии (какая сторона уплощена/срезана)
      - diag_points:     координаты центра и концов диагоналей для отрисовки
      - contour:         замкнутый 2D-контур [[x, y], ...] для визуализации

    Если h_slice не задан, уровень определяется автоматически в диапазоне [z_min, z_max]
    как высота максимального периметра.

    Требует заранее сохранённых ориентиров (PUT /scans/{id}/landmarks).
    """
    # 1. Загрузить ориентиры из БД (через RLS: чужой скан = «не найдены»)
    lm = landmarks_for_calculation(db, request.scan_id, request.version_id)

    if lm is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Анатомические ориентиры для скана {request.scan_id} не найдены. "
                "Расставьте метки (насион, левый и правый козелок) через "
                "PUT /scans/{id}/landmarks перед вычислением метрик головы."
            ),
        )

    nasion: list[float] = lm["nasion"]
    tragus_left: list[float] = lm["tragus_left"]
    tragus_right: list[float] = lm["tragus_right"]

    # 2. Загрузить mesh
    try:
        mesh = _load_mesh(request.scan_id, request.version_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки mesh: {exc}")

    # 3. Вычислить метрики головы (параметры по умолчанию — из протокола клиники)
    protocol = get_protocol(db, require_clinic(user))
    try:
        metrics = compute_head_metrics(
            mesh=mesh,
            nasion=nasion,
            tragus_left=tragus_left,
            tragus_right=tragus_right,
            h_slice=request.h_slice,
            z_min=request.z_min,
            z_max=request.z_max,
            step=request.step,
            diag_angle_deg=request.diag_angle_deg
            if request.diag_angle_deg is not None
            else protocol.diag_angle_deg,
            cvai_denominator=request.cvai_denominator or protocol.cvai_denominator,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Ошибка вычисления метрик головы: {exc}"
        )

    return metrics


# ─── POST /geometry/detect-units ──────────────────────────────────────────────────────────────


class DetectUnitsRequest(BaseModel):
    scan_id: str
    version_id: str | None = Field(default=None, description=VERSION_ID_DESCRIPTION)


class DetectUnitsResponse(BaseModel):
    scan_id: str
    detected_units: str  # "mm" | "cm" | "m" | "unknown"
    scale_to_mm: float
    max_extent_raw: float
    plausible_in_mm: bool
    ambiguous: bool  # True — подтверждение единиц обязательно (Q6)
    message: str
    # Диапазон правдоподобия для UI
    bbox_min_mm: float
    bbox_max_mm: float


@router.post("/detect-units", response_model=DetectUnitsResponse)
def detect_units_endpoint(
    request: DetectUnitsRequest, db: Client = Depends(get_user_db)
) -> DetectUnitsResponse:
    """
    Анализирует bbox скана и определяет единицы (m / cm / mm).

    Фронтенд показывает результат пользователю для подтверждения, затем
    вызывает POST /geometry/convert-units.

    Правило: проверки выполняет бэкенд; фронтенд только показывает.
    """
    try:
        mesh = _load_mesh(request.scan_id, request.version_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки mesh: {exc}")

    result = detect_units(mesh)

    return DetectUnitsResponse(
        scan_id=request.scan_id,
        detected_units=result.detected_units.value,
        scale_to_mm=result.scale_to_mm,
        max_extent_raw=result.max_extent_raw,
        plausible_in_mm=result.plausible_in_mm,
        ambiguous=result.ambiguous,
        message=result.message,
        bbox_min_mm=result.bbox_min_mm,
        bbox_max_mm=result.bbox_max_mm,
    )


# ─── POST /geometry/convert-units ────────────────────────────────────────────────────────────


class ConvertUnitsRequest(BaseModel):
    scan_id: str
    confirmed_units: str  # "mm" | "cm" | "m" — подтверждённые пользователем единицы
    parent_version_id: str  # родительская версия для сохранения новой


class ConvertUnitsResponse(BaseModel):
    scan_id: str
    original_units: str
    scale_to_mm: float
    mesh_url: str  # новая версия в мм
    max_extent_mm: float  # bbox после конвертации
    plausible_in_mm: bool


@router.post("/convert-units", response_model=ConvertUnitsResponse)
def convert_units_endpoint(
    request: ConvertUnitsRequest, db: Client = Depends(get_user_db)
) -> ConvertUnitsResponse:
    """
    Применяет конвертацию единиц к скану, сохраняет результат как новую версию.

    - Принимает подтверждённые единицы от пользователя (confirmed_units).
    - Исходный скан не изменяется; новая версия в мм сохраняется через save_mesh_as_new_version.
    - Возвращает URL новой версии для дальнейшего анализа.
    """
    # 1. Валидировать единицы
    try:
        units = ScanUnits(request.confirmed_units)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Недопустимое значение confirmed_units: '{request.confirmed_units}'. "
                f"Допустимые: mm, cm, m."
            ),
        )

    # 2. Загрузить mesh родительской версии (исходная версия неизменна)
    try:
        mesh_raw = load_version_mesh(request.parent_version_id, db=db)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки mesh: {exc}")

    # 3. Конвертировать
    mesh_mm = convert_mesh_to_mm(mesh_raw, units)

    # 4. Проверить правдоподобие после конвертации
    result_after = detect_units(mesh_mm)
    plausible = result_after.plausible_in_mm
    max_extent_mm = float(np.max(mesh_mm.extents))

    # 5. Сохранить как новую версию
    try:
        mesh_url = save_mesh_as_new_version(
            mesh_mm,
            parent_version_id=request.parent_version_id,
            author_type="algorithm",
            db=db,
            coordinate_scale=SCALE_FACTOR[units],
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка сохранения версии: {exc}")

    return ConvertUnitsResponse(
        scan_id=request.scan_id,
        original_units=units.value,
        scale_to_mm=SCALE_FACTOR[units],
        mesh_url=mesh_url,
        max_extent_mm=max_extent_mm,
        plausible_in_mm=plausible,
    )
