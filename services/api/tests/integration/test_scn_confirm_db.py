"""IT-FN-SCN-03: confirm the scan-to-case association on Postgres (TSK-SCN-03-B; FR-170, R-37;
TC-FR-170).

Completion criteria: an unconfirmed scan is refused downstream (CASE_ASSOC_NOT_CONFIRMED, the
gate landmark, measurement and design calls use); one event per confirmation.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.scn.confirm import ensure_case_confirmed
from jude_api.main import create_app
from jude_api.platform import deps
from jude_api.platform.errors import ApiError

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000ee")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000ef")
CASE = "J-0000005F"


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
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, clinic_ref, status, created_by)
                     VALUES (%s, 'A-17/2026', 'active', %s)""", (CASE, ADMIN))  # fmt: skip
    return empty_db_url


def scan(url: str, status: str = "parsed") -> uuid.UUID:
    sha = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    with psycopg.connect(url) as c:
        row = c.execute(
            """INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                   uploaded_by, import_sha, file_format, reject_reason)
               VALUES (%s, %s, %s, 'Фантом.stl', 84, %s, %s, %s, %s) RETURNING id""",
            (CASE, status, sha, TECH, sha if status == "parsed" else None,
             "stl_binary" if status == "parsed" else None,
             "FILE_UNREADABLE" if status == "rejected" else None),
        ).fetchone()  # fmt: skip
    assert row is not None
    return uuid.UUID(str(row[0]))


def client(url: str, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None,
    )  # fmt: skip
    return TestClient(app, raise_server_exceptions=False)


def confirm(url: str, scan_id: uuid.UUID, role: str = "technician", body: Any = None) -> Any:
    return client(url, role).post(f"/api/v1/scans/{scan_id}/confirm-case",
                                  json={"confirm": True} if body is None else body,
                                  headers={"Idempotency-Key": str(uuid.uuid4())})  # fmt: skip


def gate(url: str, scan_id: uuid.UUID) -> str | None:
    with app_conn(url) as c:
        try:
            ensure_case_confirmed(c, scan_id)
        except ApiError as e:
            return e.code
    return None


def events(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT object_id, user_id FROM audit.audit_event WHERE type = 'scan.case_confirmed'"
        ).fetchall()]  # fmt: skip


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_unconfirmed_scans_are_refused_downstream(url: str) -> None:
    s = scan(url)
    assert gate(url, s) == "CASE_ASSOC_NOT_CONFIRMED"
    assert confirm(url, s).status_code == 200
    assert gate(url, s) is None
    assert gate(url, uuid.uuid4()) == "NOT_FOUND"


def test_completion_criterion_one_event_per_confirmation(url: str) -> None:
    s = scan(url)
    first = confirm(url, s)
    again = confirm(url, s)  # a second statement: same answer, no second event
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json() and first.json()["case_confirmed"] is True
    assert events(url) == [(str(s), TECH)]
    other = scan(url)
    confirm(url, other)
    assert len(events(url)) == 2


# --- what is shown, refusals ---------------------------------------------------------------------


def test_the_view_shows_what_the_technician_checks(url: str) -> None:
    s = scan(url)
    view = client(url, "clinic_admin").get(f"/api/v1/scans/{s}/case-confirmation").json()
    assert (view["case_id"], view["clinic_ref"], view["file_name"]) == (CASE, "A-17/2026",
                                                                        "Фантом.stl")  # fmt: skip
    assert view["status"] == "parsed" and view["import_sha"] and view["uploaded_at"]
    assert (view["case_confirmed"], view["case_confirmed_by"]) == (False, None)
    confirm(url, s)
    after = client(url).get(f"/api/v1/scans/{s}/case-confirmation").json()
    assert (after["case_confirmed"], after["case_confirmed_by"]) == (True, str(TECH))


@pytest.mark.parametrize("status", ["uploaded", "rejected"])
def test_only_a_parsed_scan_is_confirmed(url: str, status: str) -> None:
    r = confirm(url, scan(url, status))
    assert (r.status_code, r.json()["error"]) == (409, "ILLEGAL_STATE")
    assert [g["detail"] for g in r.json()["gates"]] == [f"scan {status}"]
    assert events(url) == []


def test_an_archived_case_takes_no_confirmation(url: str) -> None:
    s = scan(url)
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now()""", (ADMIN,))  # fmt: skip
    r = confirm(url, s)
    assert (r.status_code, r.json()["error"]) == (409, "CASE_ARCHIVED")


def test_roles_and_bad_requests(url: str) -> None:
    s = scan(url)
    r = confirm(url, s, "clinic_admin")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    for body in ({"confirm": False}, {}, {"confirm": True, "x": 1}):
        r = confirm(url, s, body=body)
        assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID"), body
    r = confirm(url, uuid.uuid4())
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert events(url) == []
