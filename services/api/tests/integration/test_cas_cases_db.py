"""IT-FN-CAS-01: create a case on Postgres (TSK-CAS-01-B; FR-001, FR-002, DATA-10, SEC-18;
TC-FR-001, TC-DATA-10).

Completion criteria: a unique ID is created; the schema has no name/IIN/address/phone/DOB
fields; the event is logged.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
import itertools
import re
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.cas.cases import create_case
from jude_api.main import create_app
from jude_api.platform import deps

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000c1")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000c2")
CASES = "/api/v1/cases"
NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)

# DATA-10: direct identifiers that no table may have as a column, matched per word of the
# column name (split on "_"). "name" alone names landmarks and measurements, so a name column is
# flagged when it is about a person ("first_name", "patient_name", "mother_name", ...).
IDENTITY_WORDS = {
    "surname", "patronymic", "fio", "iin", "inn", "snils", "passport", "address", "street",
    "city", "zip", "postcode", "phone", "mobile", "email", "dob", "birth", "birthday",
    "birthdate", "born",
}  # fmt: skip
PERSON_WORDS = {
    "first", "last", "middle", "given", "family", "full", "patient", "child", "mother",
    "father", "parent", "guardian", "person",
}  # fmt: skip
# Columns that match but hold no patient identifier: staff accounts and file metadata.
NOT_PATIENT = {
    ("governance", "user", "display_name"),  # staff account (FN-IAM-05)
    ("geometry", "scan", "file_name"),  # name of the uploaded file
    ("clinical", "prescription", "file_name"),  # name of the uploaded file
}


def identifying(column: str) -> bool:
    words = set(column.lower().split("_"))
    return bool(IDENTITY_WORDS & words) or ("name" in words and bool(PERSON_WORDS & words))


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
    return empty_db_url


def client(url: str, user: uuid.UUID = ADMIN, role: str = "clinic_admin") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=user, role=role, session_id="0" * 64, ui_session_id=None
    )
    return TestClient(app, raise_server_exceptions=False)


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def rows(url: str, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(sql, params).fetchall()]


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_unique_id_created_and_event_logged(url: str) -> None:
    api = client(url)
    made = [api.post(CASES, json={}, headers=key()) for _ in range(5)]
    assert all(r.status_code == 201 for r in made), made[0].text
    ids = [r.json()["case_id"] for r in made]
    assert len(set(ids)) == 5 and all(re.fullmatch(r"J-[0-9A-HJKMNP-TV-Z]{8}", i) for i in ids)
    first = made[0].json()
    assert (first["status"], first["clinic_ref"], first["warnings"]) == ("active", None, [])
    stored = rows(url, 'SELECT case_id, status, created_by FROM clinical."case" ORDER BY 1')
    assert stored == sorted((i, "active", ADMIN) for i in ids)
    events = rows(
        url,
        "SELECT e.case_id, e.object_id, e.user_id, e.role, s.summary_after"
        " FROM audit.audit_event e LEFT JOIN audit.audit_summary s ON s.seq = e.seq"
        " WHERE e.type = 'case.created' ORDER BY e.seq",
    )
    assert [(e[0], e[1], e[2], e[3]) for e in events] == [
        (i, i, ADMIN, "clinic_admin") for i in ids
    ]
    assert events[0][4] == {"status": "active", "clinic_ref_set": False}


def test_completion_criterion_schema_has_no_direct_identifier_fields(url: str) -> None:
    """TC-DATA-10 / TC-FR-001: data model inspection over every table of every schema."""
    columns = rows(
        url,
        "SELECT table_schema, table_name, column_name FROM information_schema.columns"
        " WHERE table_schema NOT IN ('pg_catalog', 'information_schema')",
    )
    assert len(columns) > 50  # the inspection really saw the schema
    found = {c for c in columns if identifying(c[2]) and c not in NOT_PATIENT}
    assert found == set()
    for bad in ("patient_name", "first_name", "iin", "phone", "date_of_birth", "home_address"):
        assert identifying(bad), bad  # the inspection would catch them
    case_columns = {c[2] for c in columns if c[:2] == ("clinical", "case")}
    assert case_columns == {"case_id", "clinic_ref", "status", "archived_by", "archived_at",
                            "created_by", "created_at", "integrity_hold_at",
                            "integrity_hold_sha"}  # fmt: skip


# --- clinic reference ----------------------------------------------------------------------------


def test_duplicate_clinic_ref_warns_but_creates(url: str) -> None:
    api = client(url)
    one = api.post(CASES, json={"clinic_ref": "A-17/2026"}, headers=key()).json()
    two = api.post(CASES, json={"clinic_ref": "A-17/2026"}, headers=key())
    assert two.status_code == 201
    assert [w["code"] for w in two.json()["warnings"]] == ["DUPLICATE_CLINIC_REF"]
    assert two.json()["case_id"] != one["case_id"] and one["warnings"] == []
    events = rows(url, """SELECT s.summary_after FROM audit.audit_event e
                            JOIN audit.audit_summary s ON s.seq = e.seq
                           WHERE e.type = 'case.created'""")  # fmt: skip
    assert all("A-17" not in str(e[0]) for e in events)  # the reference stays out of the log
    assert events[-1][0]["clinic_ref_set"] is True


def test_an_archived_case_with_the_same_ref_is_not_a_duplicate(url: str) -> None:
    api = client(url)
    old = api.post(CASES, json={"clinic_ref": "B-1"}, headers=key()).json()["case_id"]
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now() WHERE case_id = %s""", (ADMIN, old))  # fmt: skip
    assert api.post(CASES, json={"clinic_ref": "B-1"}, headers=key()).json()["warnings"] == []


def test_clinic_ref_over_64_characters_is_refused(url: str) -> None:
    api = client(url)
    r = api.post(CASES, json={"clinic_ref": "x" * 65}, headers=key())
    assert (r.status_code, r.json()["error"]) == (422, "FIELD_TOO_LONG")
    assert [g["detail"] for g in r.json()["gates"]] == ["/clinic_ref"]
    assert rows(url, 'SELECT count(*) FROM clinical."case"') == [(0,)]
    ok = api.post(CASES, json={"clinic_ref": "Ж" * 64}, headers=key())
    assert ok.status_code == 201 and ok.json()["clinic_ref"] == "Ж" * 64


# --- refusals, retries ---------------------------------------------------------------------------


def test_a_technician_cannot_create_cases(url: str) -> None:
    r = client(url, TECH, "technician").post(CASES, json={}, headers=key())
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    assert rows(url, 'SELECT count(*) FROM clinical."case"') == [(0,)]


def test_an_id_collision_is_retried_with_a_new_id(url: str) -> None:
    who = deps.Requester(user_id=ADMIN, role="clinic_admin", session_id="0" * 64,
                         ui_session_id=None)  # fmt: skip
    ids = itertools.chain(["J-0000000A", "J-0000000A", "J-0000000A", "J-0000000B"])
    with app_conn(url) as c, c.transaction():
        first = create_case(c, who, clinic_ref=None, now=NOW, new_id=lambda: next(ids))
        second = create_case(c, who, clinic_ref=None, now=NOW, new_id=lambda: next(ids))
    assert (first["case_id"], second["case_id"]) == ("J-0000000A", "J-0000000B")


def test_a_generator_that_always_collides_fails_loudly(url: str) -> None:
    who = deps.Requester(user_id=ADMIN, role="clinic_admin", session_id="0" * 64,
                         ui_session_id=None)  # fmt: skip
    with app_conn(url) as c:
        with c.transaction():
            create_case(c, who, clinic_ref=None, now=NOW, new_id=lambda: "J-0000000C")
        with pytest.raises(RuntimeError, match="case ID"), c.transaction():
            create_case(c, who, clinic_ref=None, now=NOW, new_id=lambda: "J-0000000C")


def test_a_replayed_request_creates_one_case(url: str) -> None:
    api, headers = client(url), key()
    first = api.post(CASES, json={"clinic_ref": "R-1"}, headers=headers)
    again = api.post(CASES, json={"clinic_ref": "R-1"}, headers=headers)
    assert first.status_code == again.status_code == 201 and first.content == again.content
    assert rows(url, 'SELECT count(*) FROM clinical."case"') == [(1,)]
