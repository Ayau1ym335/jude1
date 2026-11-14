"""
backend/app/services/clinic_protocol.py

Протокол клиники хранится в clinics.settings["protocol"] (DB-12).
Чтение — клиентом пользователя (RLS: своя клиника); изменение — тоже им,
политика UPDATE на clinics разрешает его только clinic_admin.
"""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.core.exceptions import NotFoundError, UpstreamError
from app.schemas.clinic import ClinicProtocol, ClinicProtocolUpdate


def _clinic_settings(db: Any, clinic_id: UUID | str) -> dict:
    resp = (
        db.table("clinics")
        .select("id, settings")
        .eq("id", str(clinic_id))
        .maybe_single()
        .execute()
    )
    if resp is None or not resp.data:
        raise NotFoundError("Клиника пользователя не найдена.")
    return resp.data.get("settings") or {}


def get_protocol(db: Any, clinic_id: UUID | str) -> ClinicProtocol:
    """Действующий протокол; без настройки — значения по умолчанию (version 0)."""
    return ClinicProtocol(**_clinic_settings(db, clinic_id).get("protocol", {}))


def update_protocol(
    db: Any, clinic_id: UUID | str, payload: ClinicProtocolUpdate, user_id: UUID
) -> ClinicProtocol:
    """Заменяет протокол целиком и увеличивает его версию."""
    settings = _clinic_settings(db, clinic_id)
    current = ClinicProtocol(**settings.get("protocol", {}))
    new = ClinicProtocol(
        **payload.model_dump(),
        version=current.version + 1,
        updated_by=str(user_id),
        updated_at=datetime.now(timezone.utc),
    )
    settings = {**settings, "protocol": new.model_dump(mode="json")}
    resp = (
        db.table("clinics")
        .update({"settings": settings})
        .eq("id", str(clinic_id))
        .execute()
    )
    if resp is None or not resp.data:
        raise UpstreamError(
            "Протокол клиники не сохранён (нет прав или клиника не найдена)."
        )
    return new
