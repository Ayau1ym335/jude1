"""
backend/app/services/audit.py

Журнал аудита (SEC-12, решение Q10): кто, что и когда читал или выгружал
из данных пациента.

- События пишет backend service-role клиентом: у пользователей нет политик
  INSERT/UPDATE/DELETE на audit_events, подделать или стереть запись нельзя.
- Чтение и выгрузка — fail closed: если событие записать не удалось, данные
  не выдаются (HTTP 503). Создание записей журналируется по возможности:
  объект уже создан, ответ 503 спровоцировал бы повторную отправку и дубли.
"""

import logging
from typing import Any, Literal
from uuid import UUID

from app.core.auth import CurrentUser
from app.core.database import get_supabase
from app.core.exceptions import UnavailableError

logger = logging.getLogger(__name__)

AuditAction = Literal["read", "download", "create"]


def record_event(
    user: CurrentUser,
    action: AuditAction,
    entity: str,
    entity_id: UUID | str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    """
    Записывает событие аудита. Для read/download при сбое бросает HTTP 503.
    """
    row = {
        "user_id": str(user.id),
        "clinic_id": str(user.clinic_id) if user.clinic_id else None,
        "action": action,
        "entity": entity,
        "entity_id": str(entity_id) if entity_id is not None else None,
        "meta": meta or {},
    }
    try:
        get_supabase().table("audit_events").insert(row).execute()
    except Exception as exc:
        logger.error(
            "Не удалось записать событие аудита %s %s %s: %s",
            action,
            entity,
            entity_id,
            exc,
        )
        if action in ("read", "download"):
            raise UnavailableError(
                "Журнал аудита недоступен — данные пациента не выданы. Повторите позже.",
            )
