"""
backend/app/services/jobs.py

Очередь фоновых задач в таблице jobs (BE-05). Пишет и читает только
service role (у пользователей нет политик на jobs).
"""

from typing import Any

from app.core.database import get_supabase

# Типы задач
JOB_VALIDATE_SCAN = "validate_scan"


def enqueue(kind: str, payload: dict[str, Any], max_attempts: int = 3) -> dict:
    """Ставит задачу в очередь; worker (app.worker) выполнит её."""
    resp = (
        get_supabase()
        .table("jobs")
        .insert(
            {
                "kind": kind,
                "payload": payload,
                "status": "queued",
                "attempts": 0,
                "max_attempts": max_attempts,
            }
        )
        .execute()
    )
    if not resp.data:
        raise RuntimeError(
            "Supabase вернул пустой ответ при постановке задачи в очередь."
        )
    return resp.data[0]
