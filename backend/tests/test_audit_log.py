"""
backend/tests/test_audit_log.py

SEC-12 (docs/audit/DATABASE_AND_SECURITY_AUDIT.md), решение Q10: журнал
аудита фиксирует чтение и выгрузку данных пациента — кто, что, когда.

- запись делает backend (service role); пользователь не может подделать
  или удалить событие;
- при сбое записи данные не отдаются (fail closed, HTTP 503).
"""

import re
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from tests.db_override import TEST_USER, use_db
from tests.fake_supabase import FakeDb

PATIENT = str(uuid4())
PROJECT = str(uuid4())
VERSION = str(uuid4())
CREATED = "2026-11-07T09:00:00+00:00"
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"


def _user_db() -> FakeDb:
    return FakeDb(
        {
            "patients": [
                {
                    "id": PATIENT,
                    "clinic_id": str(TEST_USER.clinic_id),
                    "anonymized_identifier": "P-1",
                    "created_at": CREATED,
                }
            ],
            "project_versions": [
                {"id": VERSION, "project_id": PROJECT, "mesh_url": "processed/p/v.stl"}
            ],
            "head_measurements": [],
        }
    )


def _call(method: str, url: str, service: FakeDb):
    with (
        use_db(_user_db()),
        patch("app.services.audit.get_supabase", return_value=service),
    ):
        return TestClient(app).request(method, url)


def _events(service: FakeDb) -> list[dict]:
    return service.tables["audit_events"].rows


def test_reading_a_patient_is_logged():
    service = FakeDb({"audit_events": []})
    resp = _call("GET", f"/patients/{PATIENT}", service)

    assert resp.status_code == 200, resp.text
    [event] = _events(service)
    assert event["user_id"] == str(TEST_USER.id)
    assert event["clinic_id"] == str(TEST_USER.clinic_id)
    assert (event["action"], event["entity"], event["entity_id"]) == (
        "read",
        "patient",
        PATIENT,
    )


def test_patient_list_and_measurement_history_are_logged():
    service = FakeDb({"audit_events": []})
    _call("GET", "/patients", service)
    _call("GET", f"/patients/{PATIENT}/measurements", service)

    actions = [(e["action"], e["entity"]) for e in _events(service)]
    assert ("read", "patient_list") in actions
    assert ("read", "measurement_history") in actions


def test_mesh_download_is_logged():
    service = FakeDb({"audit_events": []})
    storage = MagicMock()
    storage.storage.from_.return_value.create_signed_url.return_value = {
        "signedURL": "u"
    }

    with patch("app.services.versioning.get_supabase", return_value=storage):
        resp = _call("GET", f"/projects/{PROJECT}/versions/{VERSION}/mesh", service)

    assert resp.status_code == 200, resp.text
    [event] = _events(service)
    assert (event["action"], event["entity"], event["entity_id"]) == (
        "download",
        "project_version",
        VERSION,
    )


def test_data_not_returned_if_audit_write_fails():
    service = FakeDb({"audit_events": []})
    service.table("audit_events").fail_insert = True

    resp = _call("GET", f"/patients/{PATIENT}", service)

    assert resp.status_code == 503
    assert "P-1" not in resp.text


def test_audit_table_is_append_only_in_migrations():
    sql = "\n".join(
        f.read_text(encoding="utf-8").lower() for f in MIGRATIONS.glob("*.sql")
    )
    assert "create table if not exists audit_events" in sql
    assert "alter table audit_events enable row level security" in sql
    policies = re.findall(
        r"create policy \"([^\"]+)\"\s+on audit_events\s+for (\w+)", sql
    )
    assert policies and {kind for _, kind in policies} == {"select"}, policies
