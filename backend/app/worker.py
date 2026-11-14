"""
backend/app/worker.py

Worker очереди задач (BE-05): отдельный процесс, не API.

    python -m app.worker

На Railway — отдельный сервис с этой командой запуска (те же переменные
окружения, что у API). Задачи берутся SQL-функцией claim_job()
(FOR UPDATE SKIP LOCKED), поэтому несколько worker'ов не возьмут одну задачу;
задачи, «зависшие» в running после падения worker'а, захватываются повторно.
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.core.database import get_supabase
from app.services.jobs import JOB_VALIDATE_SCAN
from app.services.scan_validation import mark_scan_failed, validate_scan

logger = logging.getLogger("jude.worker")

__all__ = ["JOB_VALIDATE_SCAN", "main", "run_once"]

POLL_INTERVAL_SEC = 2.0
RETRY_BASE_DELAY_SEC = 30

Handler = Callable[[dict, Any], Any]


def _validate_scan(payload: dict, db: Any) -> None:
    validate_scan(payload["scan_id"], payload["file_url"], db=db)


def _on_final_failure(job: dict, error: str, db: Any) -> None:
    """Задача исчерпала попытки: для проверки скана — пометить скан invalid."""
    if job["kind"] == JOB_VALIDATE_SCAN:
        mark_scan_failed(job["payload"]["scan_id"], error, db=db)


DEFAULT_HANDLERS: dict[str, Handler] = {JOB_VALIDATE_SCAN: _validate_scan}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def run_once(db: Any = None, handlers: dict[str, Handler] | None = None) -> bool:
    """
    Берёт одну задачу и выполняет её. False — очередь пуста.
    claim_job() уже увеличил attempts и перевёл задачу в running.
    """
    db = db if db is not None else get_supabase()
    handlers = DEFAULT_HANDLERS if handlers is None else handlers

    claimed = db.rpc("claim_job", {}).execute().data or []
    if not claimed:
        return False
    job = claimed[0]
    jobs = db.table("jobs")

    try:
        handler = handlers.get(job["kind"])
        if handler is None:
            raise RuntimeError(f"Нет обработчика для задачи типа {job['kind']!r}")
        handler(job["payload"], db)
    except Exception as exc:
        error = str(exc)
        logger.exception("Задача %s (%s) не выполнена", job["id"], job["kind"])
        if job["attempts"] >= job["max_attempts"]:
            jobs.update(
                {
                    "status": "failed",
                    "last_error": error,
                    "updated_at": _now().isoformat(),
                }
            ).eq("id", job["id"]).execute()
            _on_final_failure(job, error, db)
        else:
            delay = RETRY_BASE_DELAY_SEC * 2 ** (job["attempts"] - 1)
            jobs.update(
                {
                    "status": "queued",
                    "last_error": error,
                    "run_after": (_now() + timedelta(seconds=delay)).isoformat(),
                    "updated_at": _now().isoformat(),
                }
            ).eq("id", job["id"]).execute()
        return True

    jobs.update({"status": "done", "updated_at": _now().isoformat()}).eq(
        "id", job["id"]
    ).execute()
    return True


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    logger.info("Worker запущен")
    while True:
        try:
            if not run_once():
                time.sleep(POLL_INTERVAL_SEC)
        except Exception:
            # Сбой самой очереди (например, БД недоступна) — пауза и повтор.
            logger.exception("Ошибка цикла worker'а")
            time.sleep(POLL_INTERVAL_SEC * 5)


if __name__ == "__main__":
    main()
