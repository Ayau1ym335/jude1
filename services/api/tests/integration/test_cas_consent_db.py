"""IT-FN-CAS-04: record consent references on Postgres (TSK-CAS-04-B; SEC-12, DATA-14;
TC-SEC-12).

Completion criteria: an upload without a consent reference is refused (CONSENT_REF_MISSING, the
FN-SCN-01 gate); a change is logged (case.consent_ref_set); scope values exactly as enumerated
(INVALID_SCOPE otherwise, and the database CHECK).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg import errors
import pytest

from jude_api.domain.cas.consent import ensure_consent_for_upload
from jude_api.main import create_app
from jude_api.platform import deps
from jude_api.platform.errors import ApiError

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000c4")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000c5")
CASE = "J-0000C0C4"
REF = f"/api/v1/cases/{CASE}/consent-ref"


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
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    seed_user(empty_db_url, TECH)
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, ADMIN))  # fmt: skip
    return empty_db_url


def client(url: str, role: str = "clinic_admin") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=ADMIN if role == "clinic_admin" else TECH, role=role, session_id="0" * 64,
        ui_session_id=None,
    )  # fmt: skip
    return TestClient(app, raise_server_exceptions=False)


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def put(api: TestClient, scopes: list[Any], doc: str = "SOGL-2026-117",
        date: str = "2026-11-30") -> Any:  # fmt: skip
    return api.put(REF, json={"document_id": doc, "date": date, "scopes": scopes},
                   headers=key())  # fmt: skip


def upload_gate(url: str) -> int:
    with app_conn(url) as c:
        return ensure_consent_for_upload(c, CASE)


def upload_refusal(url: str) -> tuple[str, list[str | None]]:
    with pytest.raises(ApiError) as err:
        upload_gate(url)
    return err.value.code, [g.detail for g in err.value.gates]


def events(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT e.case_id, e.object_version, e.user_id, s.summary_after"
            " FROM audit.audit_event e JOIN audit.audit_summary s ON s.seq = e.seq"
            " WHERE e.type = 'case.consent_ref_set' ORDER BY e.seq").fetchall()]  # fmt: skip


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_upload_without_consent_reference_is_refused(url: str) -> None:
    assert upload_refusal(url) == ("CONSENT_REF_MISSING", ["none"])
    r = put(client(url), ["internal_qa"])  # recorded, but it does not cover care
    assert r.status_code == 200 and r.json()["upload_eligible"] is False
    assert upload_refusal(url) == ("CONSENT_REF_MISSING", ["version 1 without care"])
    assert put(client(url), ["care", "internal_qa"]).json()["upload_eligible"] is True
    assert upload_gate(url) == 2


def test_completion_criterion_change_is_logged_with_history_kept(url: str) -> None:
    api = client(url)
    first = put(api, ["care"]).json()
    second = put(api, ["external_sharing", "care"], doc="SOGL-2026-118", date="2026-12-01")
    assert (first["version"], second.json()["version"]) == (1, 2)
    assert second.json()["scopes"] == ["care", "external_sharing"]
    logged = events(url)
    assert [(e[0], e[1], e[2]) for e in logged] == [(CASE, 1, ADMIN), (CASE, 2, ADMIN)]
    assert logged[1][3] == {"version": 2, "scopes": ["care", "external_sharing"],
                            "document_date": "2026-12-01"}  # fmt: skip
    assert all("SOGL" not in str(e[3]) for e in logged)  # the document ID stays out of the log
    history = client(url, "technician").get(REF).json()  # both roles read
    assert [v["version"] for v in history["versions"]] == [2, 1]
    assert history["current"]["document_id"] == "SOGL-2026-118"
    assert history["versions"][1]["document_id"] == "SOGL-2026-117"  # nothing overwritten


def test_completion_criterion_scope_values_exactly_as_enumerated(url: str) -> None:
    api = client(url)
    for bad, pointers in ((["treatment"], ["/scopes/0"]), ([], ["/scopes"]),
                          (["care", "care"], ["/scopes/1"]),
                          (["CARE"], ["/scopes/0"])):  # fmt: skip
        r = put(api, bad)
        assert (r.status_code, r.json()["error"]) == (422, "INVALID_SCOPE"), bad
        assert [g["detail"] for g in r.json()["gates"]] == pointers
    assert events(url) == [] and upload_refusal(url)[0] == "CONSENT_REF_MISSING"
    with psycopg.connect(url) as c, pytest.raises(errors.CheckViolation):  # the database too
        c.execute("""INSERT INTO clinical.consent_ref (case_id, version, reference,
                         document_date, scopes, created_by)
                     VALUES (%s, 1, 'X', '2026-01-01', '{research}', %s)""",
                  (CASE, ADMIN))  # fmt: skip


# --- refusals ------------------------------------------------------------------------------------


def test_a_technician_cannot_record_consent(url: str) -> None:
    r = put(client(url, "technician"), ["care"])
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")


def test_an_archived_case_takes_no_new_consent_reference(url: str) -> None:
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now() WHERE case_id = %s""", (ADMIN, CASE))  # fmt: skip
    r = put(client(url), ["care"])
    assert (r.status_code, r.json()["error"]) == (409, "CASE_ARCHIVED")


def test_unknown_case_and_bad_fields(url: str) -> None:
    api = client(url)
    r = api.put("/api/v1/cases/J-0000ZZZZ/consent-ref",
                json={"document_id": "D", "date": "2026-01-01", "scopes": ["care"]},
                headers=key())  # fmt: skip
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert api.get("/api/v1/cases/J-0000ZZZZ/consent-ref").json()["error"] == "NOT_FOUND"
    for body in ({"document_id": "x" * 65, "date": "2026-01-01", "scopes": ["care"]},
                 {"document_id": "", "date": "2026-01-01", "scopes": ["care"]},
                 {"document_id": "D", "date": "30.11.2026", "scopes": ["care"]},
                 {"document_id": "D", "date": "2026-01-01", "scopes": ["care"],
                  "x": 1}):  # fmt: skip
        r = api.put(REF, json=body, headers=key())
        assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID"), body
    assert client(url).get(REF).json() == {"case_id": CASE, "current": None, "versions": []}


def test_a_replayed_request_records_one_version(url: str) -> None:
    api, headers = client(url), key()
    body = {"document_id": "SOGL-1", "date": "2026-11-30", "scopes": ["care"]}
    a = api.put(REF, json=body, headers=headers)
    b = api.put(REF, json=body, headers=headers)
    assert a.status_code == b.status_code == 200 and a.content == b.content
    assert len(events(url)) == 1
