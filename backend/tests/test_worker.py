"""
backend/tests/test_worker.py

BE-05 (docs/audit/BACKEND_AUDIT.md): проверка скана — устойчивая задача в
очереди (таблица jobs), а не BackgroundTasks внутри процесса API.
Перезапуск API её не теряет; сбой — повтор с паузой; после последней
попытки скан помечается invalid, а не висит в pending.
"""

import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.worker import JOB_VALIDATE_SCAN, run_once
from tests.db_override import TEST_USER, use_db
from tests.fake_supabase import FakeDb

PATIENT = str(uuid4())
SCAN = str(uuid4())
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"


def _service_with_job(attempts: int = 0, max_attempts: int = 3) -> tuple[FakeDb, dict]:
    job = {
        "id": str(uuid4()),
        "kind": JOB_VALIDATE_SCAN,
        "payload": {"scan_id": SCAN, "file_url": "clinics/c/patients/p/s.stl"},
        "status": "queued",
        "attempts": attempts,
        "max_attempts": max_attempts,
    }
    db = FakeDb(
        {"jobs": [job], "scans": [{"id": SCAN, "validation_status": "pending"}]}
    )

    def claim(_params):
        queued = [j for j in db.tables["jobs"].rows if j["status"] == "queued"]
        if not queued:
            return []
        queued[0]["status"] = "running"
        queued[0]["attempts"] += 1
        return [dict(queued[0])]

    db.rpc_handlers = {"claim_job": claim}
    return db, job


# ─── API ставит задачу в очередь ──────────────────────────────────────────────


def test_create_scan_enqueues_validation_job():
    clinic = str(TEST_USER.clinic_id)
    key = f"clinics/{clinic}/patients/{PATIENT}/{uuid4()}.stl"
    user_db = FakeDb(
        {"scans": []},
        defaults={"scans": {"uploaded_at": "2026-11-07T10:00:00+00:00"}},
    )
    service = FakeDb({"jobs": []})

    from unittest.mock import patch

    with (
        use_db(user_db),
        patch("app.services.jobs.get_supabase", return_value=service),
        patch("app.services.scan_validation.validate_scan") as validate,
    ):
        resp = TestClient(app).post(
            "/scans",
            json={"patient_id": PATIENT, "file_url": key, "file_format": "stl"},
        )

    assert resp.status_code == 201, resp.text
    validate.assert_not_called()  # не в процессе API
    [job] = service.tables["jobs"].rows
    assert job["kind"] == JOB_VALIDATE_SCAN
    assert job["payload"] == {"scan_id": resp.json()["id"], "file_url": key}
    assert job["status"] == "queued"


# ─── worker ───────────────────────────────────────────────────────────────────


def test_worker_runs_job_and_marks_it_done():
    db, job = _service_with_job()
    seen = []

    assert (
        run_once(db, handlers={JOB_VALIDATE_SCAN: lambda p, _db: seen.append(p)})
        is True
    )

    assert seen == [job["payload"]]
    assert db.tables["jobs"].rows[0]["status"] == "done"


def test_worker_returns_false_when_queue_empty():
    db, _ = _service_with_job()
    db.tables["jobs"].rows.clear()
    assert run_once(db, handlers={}) is False


def test_failed_job_is_requeued_with_backoff():
    db, _ = _service_with_job(max_attempts=3)

    def boom(_p, _db):
        raise RuntimeError("storage down")

    run_once(db, handlers={JOB_VALIDATE_SCAN: boom})

    row = db.tables["jobs"].rows[0]
    assert row["status"] == "queued"
    assert row["attempts"] == 1
    assert "storage down" in row["last_error"]
    assert datetime.fromisoformat(row["run_after"]) > datetime.now(timezone.utc)
    assert db.tables["scans"].rows[0]["validation_status"] == "pending"


def test_last_failed_attempt_marks_scan_invalid():
    db, _ = _service_with_job(attempts=2, max_attempts=3)

    def boom(_p, _db):
        raise RuntimeError("storage down")

    run_once(db, handlers={JOB_VALIDATE_SCAN: boom})

    assert db.tables["jobs"].rows[0]["status"] == "failed"
    scan = db.tables["scans"].rows[0]
    assert scan["validation_status"] == "invalid"
    assert scan["validation_errors"][0]["type"] == "PROCESSING_ERROR"


# ─── схема очереди ────────────────────────────────────────────────────────────


def test_jobs_migration_claims_with_skip_locked_and_reclaims_stale():
    sql = "\n".join(
        f.read_text(encoding="utf-8").lower() for f in MIGRATIONS.glob("*.sql")
    )
    assert "create table if not exists jobs" in sql
    assert "alter table jobs enable row level security" in sql
    assert not re.search(r"create policy [^;]* on jobs", sql), (
        "пользователям доступа нет"
    )
    assert "create or replace function claim_job" in sql
    assert "for update skip locked" in sql
    assert "locked_at < now() -" in sql  # повторный захват «зависших» задач
