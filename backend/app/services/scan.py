"""
backend/app/services/scan.py

Регистрация и чтение сканов. Запросы идут клиентом пользователя (RLS);
проверку файла выполняет worker из очереди jobs (BE-05).
"""

from typing import Any
from uuid import UUID

from app.core.exceptions import NotFoundError, PermissionDeniedError, UpstreamError
from app.schemas.scan import ScanCreate, ScanRead, clinic_folder
from app.services.jobs import JOB_VALIDATE_SCAN, enqueue

TABLE = "scans"


def create_scan_service(
    payload: ScanCreate, user_id: UUID, clinic_id: UUID, db: Any
) -> ScanRead:
    """
    Регистрирует скан и ставит проверку mesh в очередь.

    Файл должен лежать в папке клиники пользователя (clinics/<clinic_id>/…).
    Нарушение FK на patient_id превращается в понятное «пациент не найден».
    """
    if not payload.file_url.startswith(clinic_folder(clinic_id)):
        raise PermissionDeniedError(
            "Файл скана должен находиться в папке вашей клиники."
        )

    data = {
        "patient_id": str(payload.patient_id),
        "uploaded_by": str(user_id),
        "file_url": payload.file_url,
        "file_format": payload.file_format,
        "scan_source": payload.scan_source,
        "validation_status": "pending",
        "validation_errors": None,
    }

    try:
        response = db.table(TABLE).insert(data).execute()
    except Exception as exc:
        msg = str(exc)
        if "23503" in msg or "foreign key" in msg.lower():
            raise NotFoundError(
                f"Пациент с id={payload.patient_id} не найден — "
                "сначала создайте карточку пациента."
            )
        raise UpstreamError(msg)

    if not response.data:
        raise UpstreamError("Supabase вернул пустой ответ при создании скана.")

    scan_data = response.data[0]

    # Проверка mesh — задача в очереди; её выполнит worker (BE-05).
    try:
        enqueue(
            JOB_VALIDATE_SCAN,
            {"scan_id": str(scan_data["id"]), "file_url": scan_data["file_url"]},
        )
    except Exception as exc:
        # Скан зарегистрирован, но остаётся pending без задачи — сообщаем явно.
        raise UpstreamError(
            f"Скан сохранён, но проверку не удалось поставить в очередь: {exc}"
        )

    return ScanRead(**scan_data)


def get_scan_service(scan_id: UUID, db: Any) -> ScanRead:
    """Метаданные и статус проверки скана; чужой скан (RLS) — «не найден»."""
    try:
        response = (
            db.table(TABLE).select("*").eq("id", str(scan_id)).maybe_single().execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))

    if response is None or response.data is None:
        raise NotFoundError(f"Скан с id={scan_id} не найден.")
    return ScanRead(**response.data)
