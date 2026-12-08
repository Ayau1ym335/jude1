"""IT-FN-CFG-08: the real-patient-data gate on Postgres (TSK-CFG-08-B; SEC-17, VER-22;
TC-SEC-17).

Completion criteria: with the flag false an upload is refused (REAL_DATA_DISABLED); enabling
without both record IDs is refused (PRIVACY_RECORD_REQUIRED); enabling is logged
(config.published, controlled, naming the section). The gate reads the version that
publication activated.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.cfg.active import load_active
from jude_api.domain.cfg.privacy_gate import ensure_real_data_allowed
from jude_api.main import create_app
from jude_api.platform import config_safety, deps
from jude_api.platform.errors import ApiError

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000b8")
DRAFT = "/api/v1/config/draft"
RECORDS = {"decision_record_id": "DR-2026-11-12", "ver22_record_id": "VER22-0001"}


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    return empty_db_url


def client(url: str, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH, role=role, session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[config_safety.environment] = lambda: "production"
    return TestClient(app, raise_server_exceptions=False)


def key(**extra: str) -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4()), **extra}


def publish(api: TestClient, sections: dict[str, Any]) -> Any:
    api.post(DRAFT, json={"test_only": False}, headers=key())
    for name, value in sections.items():
        rev = api.get(DRAFT).json()["revision"]
        r = api.put(f"{DRAFT}/sections/{name}", json={"value": value},
                    headers=key(**{"If-Match": f'"{rev}"'}))  # fmt: skip
        assert r.status_code == 200, r.text
    rev = api.get(DRAFT).json()["revision"]
    return api.post(f"{DRAFT}/publish", json={}, headers=key(**{"If-Match": f'"{rev}"'}))


def gate(url: str) -> Any:
    with app_conn(url) as c:
        return ensure_real_data_allowed(load_active(c), "production")


def gate_refusal(url: str) -> tuple[str, list[str | None]]:
    with pytest.raises(ApiError) as err:
        gate(url)
    return err.value.code, [g.detail for g in err.value.gates]


def published_events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'config.published' ORDER BY e.seq"
        ).fetchall()
        return [r[0] for r in rows]


def test_completion_criterion_flag_false_refuses_an_upload(url: str) -> None:
    assert gate_refusal(url) == ("CONFIG_NOT_SET", ["real_patient_data_enabled"])  # nothing yet
    r = publish(client(url), {"real_patient_data_enabled": False})
    assert r.status_code == 201, r.text
    assert gate_refusal(url) == ("REAL_DATA_DISABLED", ["real_patient_data_enabled"])


def test_completion_criterion_enabling_without_both_record_ids_is_refused(url: str) -> None:
    api = client(url)
    r = publish(api, {"real_patient_data_enabled": True})
    assert (r.status_code, r.json()["error"]) == (422, "PRIVACY_RECORD_REQUIRED")
    assert [g["detail"] for g in r.json()["gates"]] == ["/sections/privacy_records"]
    half = {"decision_record_id": "DR-2026-11-12"}  # the schema needs both IDs
    rev = api.get(DRAFT).json()["revision"]
    edit = api.put(f"{DRAFT}/sections/privacy_records", json={"value": half},
                   headers=key(**{"If-Match": f'"{rev}"'}))  # fmt: skip
    assert (edit.status_code, edit.json()["error"]) == (422, "CONFIG_SCHEMA")
    assert gate_refusal(url)[0] == "CONFIG_NOT_SET"  # still closed: nothing was published


def test_completion_criterion_enabling_is_logged_and_opens_the_gate(url: str) -> None:
    api = client(url)
    assert publish(api, {"real_patient_data_enabled": False}).status_code == 201
    r = publish(api, {"real_patient_data_enabled": True, "privacy_records": RECORDS})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["controlled"] is True and body["state"] == "active"
    assert body["changed_sections"] == ["privacy_records", "real_patient_data_enabled"]
    event = published_events(url)[-1]
    assert event["version"] == body["version"] and event["controlled"] is True
    assert event["changed_sections"] == ["privacy_records", "real_patient_data_enabled"]
    state = gate(url)
    assert (state.basis, state.config_version) == ("enabled", body["version"])


def test_turning_it_off_again_closes_the_gate(url: str) -> None:
    api = client(url)
    publish(api, {"real_patient_data_enabled": True, "privacy_records": RECORDS})
    assert gate(url).basis == "enabled"
    r = publish(api, {"real_patient_data_enabled": False})
    assert r.status_code == 201 and r.json()["controlled"] is True
    assert gate_refusal(url) == ("REAL_DATA_DISABLED", ["real_patient_data_enabled"])


def test_only_technicians_change_the_gate(url: str) -> None:
    r = client(url, "clinic_admin").post(DRAFT, json={"test_only": False}, headers=key())
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
