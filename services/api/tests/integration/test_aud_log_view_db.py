"""IT-FN-AUD-04: view and filter the audit log on Postgres (TSK-AUD-04-B; FR-122, NFR-08;
TC-FR-122).

Completion criterion: the filtered view's count equals the filtered CSV row count. The CSV
(FN-AUD-05) uses ``select_events`` without a limit; here the view's ``total`` equals the number
of those rows for every filter, and the pages together are exactly those rows.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.aud.log_view import AuditFilter, select_events
from jude_api.main import create_app
from jude_api.platform import aud, deps

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d4")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d5")
AUDIT = "/api/v1/audit"
T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    """12 events: 3 cases x (created, consent) by the admin, archived x2, logins by the tech."""
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    seed_user(empty_db_url, TECH)
    plan: list[tuple[str, uuid.UUID, str, str | None]] = []
    for case in ("J-0000000A", "J-0000000B", "J-0000000C"):
        plan += [("case.created", ADMIN, "clinic_admin", case),
                 ("case.consent_ref_set", ADMIN, "clinic_admin", case)]  # fmt: skip
    plan += [("case.archived", ADMIN, "clinic_admin", "J-0000000A"),
             ("case.archived", ADMIN, "clinic_admin", "J-0000000B")]  # fmt: skip
    plan += [("auth.login", TECH, "technician", None)] * 4
    with app_conn(empty_db_url) as c:
        for minute, (etype, user, role, target) in enumerate(plan):
            with c.transaction():
                aud.append(c, aud.AuditEvent(etype, user, role, object_type="case",
                                             object_id=target, case_id=target,
                                             summary_after={"n": minute}),
                           now=T0 + timedelta(minutes=minute))  # fmt: skip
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


def at(minute: int) -> str:
    return (T0 + timedelta(minutes=minute)).isoformat()


FILTERS: list[tuple[dict[str, Any], int]] = [
    ({}, 12),
    ({"case_id": "J-0000000A"}, 3),
    ({"user_id": str(TECH)}, 4),
    ({"type": "case.archived"}, 2),
    ({"type": "case.created", "case_id": "J-0000000C"}, 1),
    ({"at_from": at(2), "at_to": at(5)}, 4),  # inclusive at both ends
    ({"at_from": at(11)}, 1),
    ({"at_to": at(0)}, 1),
    ({"user_id": str(ADMIN), "type": "auth.login"}, 0),
]


def as_filter(params: dict[str, Any]) -> AuditFilter:
    return AuditFilter(
        case_id=params.get("case_id"),
        user_id=uuid.UUID(params["user_id"]) if "user_id" in params else None,
        type=params.get("type"),
        at_from=datetime.fromisoformat(params["at_from"]) if "at_from" in params else None,
        at_to=datetime.fromisoformat(params["at_to"]) if "at_to" in params else None,
    )


@pytest.mark.parametrize(("params", "expected"), FILTERS)
def test_completion_criterion_view_count_equals_csv_row_count(
    url: str, params: dict[str, Any], expected: int
) -> None:
    api = client(url)
    first = api.get(AUDIT, params={**params, "page_size": 5})
    assert first.status_code == 200, first.text
    total = first.json()["total"]
    with app_conn(url) as c:
        csv_rows = select_events(c, as_filter(params), limit=None)  # what FN-AUD-05 writes
    assert total == len(csv_rows) == expected
    pages = []
    for page in range(1, 5):  # 12 events at most: three pages of 5, then an empty one
        pages += api.get(AUDIT, params={**params, "page": page, "page_size": 5}).json()["items"]
    assert [p["seq"] for p in pages] == [r["seq"] for r in csv_rows]


def test_rows_are_newest_first_with_who_did_what(url: str) -> None:
    body = client(url).get(AUDIT, params={"case_id": "J-0000000B"}).json()
    rows = body["items"]
    assert [r["type"] for r in rows] == ["case.archived", "case.consent_ref_set", "case.created"]
    assert rows[0]["user_id"] == str(ADMIN) and rows[0]["role"] == "clinic_admin"
    assert rows[0]["at_utc"].startswith("2026-12-01T08:07:00") and rows[0]["summary_after"]
    assert (body["page"], body["page_size"], body["total"]) == (1, 50, 3)


@pytest.mark.parametrize(
    ("params", "details"),
    [
        ({"type": "case.nonsense"}, ["type"]),
        ({"at_from": at(5), "at_to": at(2)}, ["at_from > at_to"]),
        ({"at_from": "2026-12-01T08:00:00"}, ["at_from"]),  # no UTC offset
    ],
)
def test_invalid_filters_are_refused(url: str, params: dict[str, Any], details: list[str]) -> None:
    r = client(url).get(AUDIT, params=params)
    assert (r.status_code, r.json()["error"]) == (422, "INVALID_FILTER")
    assert [g["detail"] for g in r.json()["gates"]] == details


@pytest.mark.parametrize(
    "params",
    [{"page": 0}, {"page_size": 201}, {"case_id": "case-1"}, {"user_id": "not-a-uuid"},
     {"at_from": "yesterday"}],
)  # fmt: skip
def test_malformed_parameters_are_request_invalid(url: str, params: dict[str, Any]) -> None:
    r = client(url).get(AUDIT, params=params)
    assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID")


def test_only_the_clinic_admin_reads_the_log(url: str) -> None:
    r = client(url, "technician").get(AUDIT)
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")


def test_reading_leaves_the_api_role_without_audit_access(url: str) -> None:
    """The read switches to audit_append and back: the API role still cannot see the log."""
    with app_conn(url) as c:
        assert select_events(c, AuditFilter(), limit=1)
        assert c.execute("SELECT current_user").fetchone() == ("app_rw",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT count(*) FROM audit.audit_event")
