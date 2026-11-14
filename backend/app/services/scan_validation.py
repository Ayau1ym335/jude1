"""
backend/app/services/scan_validation.py

Проверка загруженного скана: скачивание, validate_mesh, превью, статус в scans.
Выполняется worker'ом из очереди jobs (BE-05), а не внутри процесса API.

Временные сбои (Storage, БД) поднимаются исключением — worker повторит задачу.
Недопустимый файл — это результат проверки (validation_status='invalid'),
а не исключение.
"""

import logging
import os
import tempfile
from typing import Any

from app.core.config import get_settings
from app.core.database import get_supabase
from app.schemas.scan import STORAGE_KEY_PATTERN
from app.services.geometry.messages import VALIDATION_MESSAGES
from app.services.geometry.preview import create_preview_mesh
from app.services.geometry.validator import validate_mesh
from app.services.mesh_loader import download_scan_file_to_tempfile

logger = logging.getLogger(__name__)

TABLE = "scans"


def _issue(code: str) -> dict:
    return {"type": code, "message": VALIDATION_MESSAGES.get(code, code)}


def preview_storage_key(file_url: str, scan_id: str) -> str | None:
    """
    Ключ превью рядом с исходным файлом, в папке его клиники (SEC-03).
    None — исходный файл вне clinics/<clinic_id>/ (старые ключи до P0).
    """
    if ".." in file_url or not STORAGE_KEY_PATTERN.match(file_url):
        return None
    folder, _, name = file_url.rpartition("/")
    ext = os.path.splitext(name)[1]
    return f"{folder}/previews/preview_{scan_id}{ext}"


def _upload_preview(
    db: Any, scan_id: str, file_url: str, source_path: str
) -> tuple[str, int] | None:
    """Строит и загружает превью; None, если превью не нужно или не удалось."""
    preview_path = preview_storage_key(file_url, scan_id)
    if preview_path is None:
        logger.warning("Скан %s вне папки клиники — превью не создаётся", scan_id)
        return None
    try:
        preview_mesh = create_preview_mesh(source_path)
        if preview_mesh is None:
            return None
        ext = os.path.splitext(preview_path)[1]
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp_name = tmp.name
        # Файл закрыт — экспорт и чтение без PermissionError на Windows
        try:
            preview_mesh.export(tmp_name)
            with open(tmp_name, "rb") as f:
                db.storage.from_("scan-files").upload(
                    path=preview_path,
                    file=f.read(),
                    file_options={"x-upsert": "true"},
                )
        finally:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
        return preview_path, len(preview_mesh.faces)
    except Exception:
        # Превью не обязательно: скан остаётся провалидированным.
        logger.exception("Не удалось построить превью скана %s", scan_id)
        return None


def validate_scan(scan_id: str, file_url: str, db: Any = None) -> str:
    """
    Проверяет скан и записывает результат в scans. Возвращает validation_status.

    Raises:
        Exception — временный сбой (скачивание, запись статуса): задачу повторить.
    """
    db = db if db is not None else get_supabase()
    tmp_path = download_scan_file_to_tempfile(file_url, db=db)
    try:
        result = validate_mesh(tmp_path)
        update: dict[str, Any] = {}
        errors = result["errors"]
        skipped = (
            get_settings().skip_scan_validation
            and not result["valid"]
            and "INVALID_FORMAT" not in errors  # нечитаемый файл использовать нельзя
        )
        if skipped:
            # SKIP_SCAN_VALIDATION (только development): замечания не блокируют скан,
            # но остаются видны как предупреждения.
            logger.warning("Скан %s принят без проверки геометрии: %s", scan_id, errors)
            result = {"valid": True, "warnings": list(errors)}
        if not result["valid"]:
            update["validation_status"] = "invalid"
            issues = [_issue(code) for code in result["errors"]]
        else:
            update["validation_status"] = "valid"
            # Предупреждения не блокируют скан (например, подтвердить единицы)
            issues = [_issue(code) for code in result.get("warnings", [])]
            preview = _upload_preview(db, scan_id, file_url, tmp_path)
            if preview is not None:
                update["preview_mesh_url"], update["preview_face_count"] = preview
        update["validation_errors"] = issues or None
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    db.table(TABLE).update(update).eq("id", scan_id).execute()
    return update["validation_status"]


def mark_scan_failed(scan_id: str, error: str, db: Any = None) -> None:
    """Последняя попытка проверки не удалась — скан не остаётся в pending."""
    db = db if db is not None else get_supabase()
    msg = VALIDATION_MESSAGES["PROCESSING_ERROR"]
    db.table(TABLE).update(
        {
            "validation_status": "invalid",
            "validation_errors": [
                {"type": "PROCESSING_ERROR", "message": f"{msg} Детали: {error}"}
            ],
        }
    ).eq("id", scan_id).execute()
