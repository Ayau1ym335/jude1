"""IT-FN-CAS-05: secondary-use permission per scan on Postgres (TSK-CAS-05-B; DATA-14;
TC-DATA-14).

Completion criteria: a new scan is not_permitted; a technician's change is refused (403); a
change is logged (one ``scan.secondary_use_changed`` event).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.main import create_app
from jude_api.platform import deps

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000f5")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000f6")
CASE = "J-00000062"


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


def consent(url: str, version: int, scopes: str) -> None:
    with psycopg.connect(url) as c:
        c.execute(
            "INSERT INTO clinical.consent_ref (case_id, version, reference, document_date, scopes,"
            " created_by) VALUES (%s, %s, 'SOGL-1', '2026-11-30', %s, %s)",
            (CASE, version, scopes, ADMIN),
        )


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, ADMIN))  # fmt: skip
    consent(empty_db_url, 1, "{care,internal_qa,model_development}")
    return empty_db_url


def scan(url: str) -> uuid.UUID:
    sha = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    with psycopg.connect(url) as c:
        row = c.execute(
            """INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                   uploaded_by) VALUES (%s, 'uploaded', %s, 'x.stl', 84, %s) RETURNING id""",
            (CASE, sha, TECH),
        ).fetchone()  # fmt: skip
    assert row is not None
    return uuid.UUID(str(row[0]))


def client(url: str, role: str = "clinic_admin") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=ADMIN if role == "clinic_admin" else TECH, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    return TestClient(app, raise_server_exceptions=False)


def put(url: str, scan_id: uuid.UUID, body: Any, role: str = "clinic_admin") -> Any:
    return client(url, role).put(f"/api/v1/scans/{scan_id}/secondary-use", json=body,
                                 headers={"Idempotency-Key": str(uuid.uuid4())})  # fmt: skip


def get(url: str, scan_id: uuid.UUID, role: str = "technician") -> dict[str, Any]:
    r = client(url, role).get(f"/api/v1/scans/{scan_id}/secondary-use")
    assert r.status_code == 200, r.text
    return dict(r.json())


def events(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT e.object_id, e.user_id, s.summary_before, s.summary_after"
            " FROM audit.audit_event e JOIN audit.audit_summary s ON s.seq = e.seq"
            " WHERE e.type = 'scan.secondary_use_changed' ORDER BY e.seq").fetchall()]  # fmt: skip


def errors(r: Any) -> tuple[int, str, list[str]]:
    body = r.json()
    return r.status_code, body["error"], [g["detail"] for g in body.get("gates", [])]


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_a_new_scan_is_not_permitted(url: str) -> None:
    view = get(url, scan(url))
    assert (view["level"], view["consent_version"], view["history"]) == ("not_permitted", None, [])


def test_completion_criterion_a_technician_change_is_refused(url: str) -> None:
    s = scan(url)
    r = put(url, s, {"level": "internal_qa", "consent_version": 1}, role="technician")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    assert get(url, s)["level"] == "not_permitted" and events(url) == []


def test_completion_criterion_a_change_is_logged_with_history(url: str) -> None:
    s = scan(url)
    r = put(url, s, {"level": "model_development", "consent_version": 1})
    assert r.status_code == 200, r.text
    assert (r.json()["level"], r.json()["consent_version"]) == ("model_development", 1)
    assert events(url) == [(str(s), ADMIN, {"level": "not_permitted", "consent_version": None},
                            {"level": "model_development", "consent_version": 1})]  # fmt: skip
    put(url, s, {"level": "not_permitted"})  # withdrawing needs no consent
    view = get(url, s, "clinic_admin")
    assert view["level"] == "not_permitted" and view["consent_version"] is None
    assert [(h["seq"], h["level"]) for h in view["history"]] == [
        (2, "not_permitted"), (1, "model_development")]  # fmt: skip
    assert view["history"][0]["changed_by"] == str(ADMIN) and len(events(url)) == 2


# --- refusals ------------------------------------------------------------------------------------


def test_a_level_beyond_the_consent_scopes_is_not_covered(url: str) -> None:
    s = scan(url)
    r = put(url, s, {"level": "external_sharing", "consent_version": 1})
    assert errors(r) == (422, "SCOPE_NOT_COVERED", ["external_sharing"])
    consent(url, 2, "{care,model_development}")  # model development without internal QA
    r = put(url, s, {"level": "model_development", "consent_version": 2})
    assert errors(r) == (422, "SCOPE_NOT_COVERED", ["internal_qa"])
    consent(url, 3, "{care}")
    r = put(url, s, {"level": "model_development", "consent_version": 3})
    assert errors(r) == (422, "SCOPE_NOT_COVERED", ["internal_qa", "model_development"])
    assert events(url) == [] and get(url, s)["history"] == []


def test_the_consent_reference_must_exist_and_be_current(url: str) -> None:
    s = scan(url)
    assert errors(put(url, s, {"level": "internal_qa"})) == (409, "CONSENT_REF_MISSING", ["none"])
    assert errors(put(url, s, {"level": "internal_qa", "consent_version": 9})) == (
        409, "CONSENT_REF_MISSING", ["version 9 not found"])  # fmt: skip
    consent(url, 2, "{care,internal_qa}")
    assert errors(put(url, s, {"level": "internal_qa", "consent_version": 1})) == (
        409, "ILLEGAL_STATE", ["consent version 1 superseded by 2"])  # fmt: skip
    assert put(url, s, {"level": "internal_qa", "consent_version": 2}).status_code == 200


def test_the_same_level_again_is_no_change(url: str) -> None:
    s = scan(url)
    first = put(url, s, {"level": "internal_qa", "consent_version": 1}).json()
    again = put(url, s, {"level": "internal_qa", "consent_version": 1}).json()
    assert first == again and len(again["history"]) == 1 and len(events(url)) == 1
    put(url, s, {"level": "not_permitted", "consent_version": 1})  # the version is ignored
    put(url, s, {"level": "not_permitted"})
    assert len(get(url, s)["history"]) == 2 and len(events(url)) == 2


def test_bad_requests_unknown_scans_and_archived_cases(url: str) -> None:
    s = scan(url)
    for body in ({"level": "public"}, {}, {"level": "internal_qa", "consent_version": 0},
                 {"level": "internal_qa", "consent_version": 1, "x": 1}):  # fmt: skip
        assert put(url, s, body).json()["error"] == "REQUEST_INVALID", body
    r = put(url, uuid.uuid4(), {"level": "internal_qa", "consent_version": 1})
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    r = client(url).get(f"/api/v1/scans/{uuid.uuid4()}/secondary-use")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now()""", (ADMIN,))  # fmt: skip
    r = put(url, s, {"level": "internal_qa", "consent_version": 1})
    assert (r.status_code, r.json()["error"]) == (409, "CASE_ARCHIVED")
    assert get(url, s)["level"] == "not_permitted"  # reading stays allowed


def test_the_history_is_append_only_for_the_application(url: str) -> None:
    s = scan(url)
    put(url, s, {"level": "internal_qa", "consent_version": 1})
    with app_conn(url) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE clinical.scan_secondary_use SET level = 'external_sharing'")
