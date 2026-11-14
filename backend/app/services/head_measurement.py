"""
backend/app/services/head_measurement.py

История измерений головы. Числа считает сервер по mesh и снимку ориентиров
версии (CLIN-02); сохраняется полное происхождение результата.
"""

import hashlib
from typing import Any
from uuid import UUID

from app.core.exceptions import NotFoundError, UpstreamError, ValidationError
from app.schemas.head_measurement import (
    HeadMeasurementList,
    HeadMeasurementRead,
    MeasurementRequest,
)
from app.services.clinic_protocol import get_protocol
from app.services.head_metrics import compute_head_metrics
from app.services.landmark import scan_of_version
from app.services.mesh_loader import load_version_mesh
from app.services.versioning import get_version_landmarks

TABLE = "head_measurements"

LANDMARK_KEYS = ("nasion", "tragus_left", "tragus_right")
MEASUREMENT_FIELDS = (
    "width_mm",
    "length_mm",
    "cephalic_index",
    "circumference_mm",
    "diag_a_mm",
    "diag_b_mm",
    "cva_mm",
    "cvai_percent",
)


def _library_versions() -> dict[str, str]:
    import numpy
    import scipy
    import shapely
    import trimesh

    return {
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "shapely": shapely.__version__,
        "trimesh": trimesh.__version__,
    }


def _version_context(db: Any, version_id: str) -> tuple[str, str]:
    """(scan_id, patient_id) версии; 404, если версия недоступна (RLS)."""
    scan_id = scan_of_version(db, version_id)
    resp = (
        db.table("scans")
        .select("id, patient_id")
        .eq("id", scan_id)
        .maybe_single()
        .execute()
    )
    if resp is None or resp.data is None:
        raise NotFoundError(f"Скан с id={scan_id} не найден.")
    return str(resp.data["id"]), str(resp.data["patient_id"])


def create_measurement_service(
    version_id: UUID, payload: MeasurementRequest, clinic_id: UUID, db: Any
) -> HeadMeasurementRead:
    """
    Считает метрики по mesh и снимку ориентиров версии и сохраняет их в историю.

    Сохраняются: версия, снимок ориентиров, хэш геометрии (STL-экспорт mesh),
    все параметры расчёта, версии библиотек и algorithm_version, заданный
    сервером. patient_id берётся из скана проекта, а не от клиента.
    Незаданные знаменатель CVAI и угол диагоналей — из протокола клиники (Q3).
    """
    scan_id, patient_id = _version_context(db, str(version_id))

    landmarks = get_version_landmarks(str(version_id), db=db)
    if not landmarks:
        raise ValidationError(
            "Расставьте ориентиры (насион и козелки) в этой версии проекта."
        )

    try:
        mesh = load_version_mesh(str(version_id), db=db)
    except ValueError as exc:
        raise NotFoundError(str(exc))
    except Exception as exc:
        raise UpstreamError(f"Ошибка загрузки mesh: {exc}")

    protocol = get_protocol(db, clinic_id)
    params = payload.model_dump()
    if params["cvai_denominator"] is None:
        params["cvai_denominator"] = protocol.cvai_denominator
    if params["diag_angle_deg"] is None:
        params["diag_angle_deg"] = protocol.diag_angle_deg
    try:
        metrics = compute_head_metrics(
            mesh=mesh,
            nasion=landmarks["nasion"],
            tragus_left=landmarks["tragus_left"],
            tragus_right=landmarks["tragus_right"],
            **params,
        )
    except ValueError as exc:
        raise ValidationError(str(exc))

    row: dict = {
        "scan_id": scan_id,
        "patient_id": patient_id,
        "version_id": str(version_id),
        "algorithm_version": metrics["algorithm_version"],
        "slice_z": metrics["slice_height_mm"],
        "params": {
            **params,
            "auto_slice": payload.h_slice is None,
            "protocol_version": protocol.version,
            "landmarks": {k: landmarks[k] for k in LANDMARK_KEYS},
            "mesh_sha256": hashlib.sha256(mesh.export(file_type="stl")).hexdigest(),
            "library_versions": _library_versions(),
        },
    }
    for field in MEASUREMENT_FIELDS:
        row[field] = metrics[field]

    try:
        resp = db.table(TABLE).insert(row).execute()
    except Exception as exc:
        raise UpstreamError(f"Ошибка сохранения измерения: {exc}")

    if not resp.data:
        raise UpstreamError("Supabase вернул пустой ответ при сохранении измерения.")
    return HeadMeasurementRead(**resp.data[0])


def list_measurements_service(
    patient_id: UUID, limit: int, offset: int, db: Any
) -> HeadMeasurementList:
    """Измерения пациента, новые сначала. RLS ограничивает их клиникой пользователя."""
    patient = (
        db.table("patients")
        .select("id")
        .eq("id", str(patient_id))
        .maybe_single()
        .execute()
    )
    if patient is None or patient.data is None:
        raise NotFoundError(f"Пациент с id={patient_id} не найден.")

    try:
        resp = (
            db.table(TABLE)
            .select("*", count="exact")
            .eq("patient_id", str(patient_id))
            .order("measured_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))

    total = resp.count if resp.count is not None else len(resp.data)
    items = [HeadMeasurementRead(**row) for row in resp.data]
    return HeadMeasurementList(items=items, total=total, limit=limit, offset=offset)
