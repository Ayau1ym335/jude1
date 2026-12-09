"""IT-FN-AUD-03: verify the audit hash chain on Postgres (TSK-AUD-03-J; SEC-03, FR-121, SEC-14;
TC-FR-121, TC-SEC-03, TC-SEC-14).

Completion criteria: altering one stored event is detected at that event; deleting one row is
detected as a seq gap. The tests tamper as the database superuser with triggers off
(``session_replication_role = replica``), which is what an attacker with that access could do;
the application roles cannot change the log at all.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import logging
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.aud.verify import run_nightly_once, verify_chain
from jude_api.main import create_app
from jude_api.platform import aud, deps

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d6")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d7")
T0 = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
N = 10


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
    with app_conn(empty_db_url) as c:
        for i in range(N):
            with c.transaction():
                aud.append(c, aud.AuditEvent("case.created", ADMIN, "clinic_admin",
                                             object_type="case", object_id=f"J-0000000{i}",
                                             summary_after={"i": i}),
                           now=T0 + timedelta(minutes=i))  # fmt: skip
    return empty_db_url


def check(url: str, **kw: Any) -> Any:
    with app_conn(url) as c, c.transaction():
        return verify_chain(c, **kw)


def tamper(url: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    with psycopg.connect(url) as c:
        c.execute("SET session_replication_role = replica")
        c.execute(sql, params)


# --- completion criteria -------------------------------------------------------------------------


def test_an_intact_chain_verifies(url: str) -> None:
    r = check(url)
    assert (r.ok, r.checked, r.first_broken_seq, r.reason) == (True, N, None, None)


@pytest.mark.parametrize(
    ("column", "value"),
    [("type", "case.archived"), ("object_id", "J-0000ZZZZ"), ("user_id", str(TECH)),
     ("at_utc", "2020-01-01T00:00:00Z"), ("case_id", "J-00000001")],
)  # fmt: skip
def test_completion_criterion_altering_one_event_is_detected_at_that_event(
    url: str, column: str, value: Any
) -> None:
    tamper(url, f"UPDATE audit.audit_event SET {column} = %s WHERE seq = 6", (value,))  # noqa: S608
    r = check(url)
    assert (r.ok, r.first_broken_seq, r.reason, r.checked) == (False, 6, "hash_mismatch", 5)


def test_completion_criterion_deleting_one_row_is_a_seq_gap(url: str) -> None:
    tamper(url, "DELETE FROM audit.audit_summary WHERE seq = 4")
    tamper(url, "DELETE FROM audit.audit_event WHERE seq = 4")
    r = check(url)
    assert (r.ok, r.first_broken_seq, r.reason, r.checked) == (False, 4, "seq_gap", 3)


# --- other breaks --------------------------------------------------------------------------------


def test_deleting_the_last_rows_is_a_head_mismatch(url: str) -> None:
    tamper(url, "DELETE FROM audit.audit_summary WHERE seq > 8")
    tamper(url, "DELETE FROM audit.audit_event WHERE seq > 8")
    r = check(url)
    assert (r.ok, r.first_broken_seq, r.reason, r.checked) == (False, 9, "head_mismatch", 8)


def test_rewritten_hashes_are_caught(url: str) -> None:
    tamper(url, "UPDATE audit.audit_event SET hash = %s WHERE seq = 3", ("0" * 64,))
    assert (check(url).first_broken_seq, check(url).reason) == (3, "hash_mismatch")


def test_a_relinked_row_is_a_prev_hash_mismatch(url: str) -> None:
    tamper(url, "UPDATE audit.audit_event SET prev_hash = %s WHERE seq = 7", ("f" * 64,))
    assert (check(url).first_broken_seq, check(url).reason) == (7, "prev_hash_mismatch")


def test_the_summary_is_outside_the_hash(url: str) -> None:
    """IDR-06: the erasable summary is not part of the chain; erasing it breaks nothing."""
    tamper(url, "UPDATE audit.audit_summary SET summary_after = NULL WHERE seq = 2")
    assert check(url).ok


def test_a_range_is_checked_from_the_row_before_it(url: str) -> None:
    tamper(url, "UPDATE audit.audit_event SET type = 'x.y' WHERE seq = 9")
    r = check(url, from_seq=3, to_seq=6)
    assert (r.ok, r.checked, r.from_seq, r.to_seq) == (True, 4, 3, 6)
    r = check(url, from_seq=7)
    assert (r.ok, r.first_broken_seq) == (False, 9)


def test_the_chain_verifies_after_further_appends(url: str) -> None:
    with app_conn(url) as c:
        for _ in range(3):
            with c.transaction():
                aud.append(c, aud.AuditEvent("auth.login", TECH, "technician"), now=T0)
    assert check(url).checked == N + 3


# --- API, record, incident -----------------------------------------------------------------------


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


def verified_events(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT e.user_id, s.summary_after FROM audit.audit_event e"
            " JOIN audit.audit_summary s ON s.seq = e.seq"
            " WHERE e.type = 'audit.verified' ORDER BY e.seq"
        ).fetchall()
        return [tuple(r) for r in rows]


def test_the_admin_runs_a_check_and_it_is_recorded(url: str, caplog: Any) -> None:
    r = client(url).post("/api/v1/audit/verify", json={}, headers=key())
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["checked"] == N
    tamper(url, "UPDATE audit.audit_event SET role = 'technician' WHERE seq = 5")
    with caplog.at_level(logging.ERROR, logger="jude_api.audit_verify"):
        bad = client(url).post("/api/v1/audit/verify", json={}, headers=key())
    assert bad.json()["ok"] is False and bad.json()["first_broken_seq"] == 5
    assert any(rec.message == "audit.chain_broken" for rec in caplog.records)  # the incident
    events = verified_events(url)
    assert [e[0] for e in events] == [ADMIN, ADMIN]
    assert events[1][1]["reason"] == "hash_mismatch" and events[1][1]["scheduled"] is False


def test_only_the_clinic_admin_runs_the_check_and_ranges_are_ordered(url: str) -> None:
    r = client(url, "technician").post("/api/v1/audit/verify", json={}, headers=key())
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    r = client(url).post("/api/v1/audit/verify", json={"from_seq": 5, "to_seq": 2}, headers=key())
    assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID")


def test_the_nightly_check_runs_once_per_24_hours(url: str) -> None:
    with app_conn(url) as c:
        first = run_nightly_once(c, T0 + timedelta(hours=1))
        again = run_nightly_once(c, T0 + timedelta(hours=5))
        later = run_nightly_once(c, T0 + timedelta(hours=25, minutes=1))
    assert first is not None and first.ok and again is None and later is not None
    events = verified_events(url)
    assert [e[0] for e in events] == [None, None]  # system runs: no user
    assert all(e[1]["scheduled"] for e in events)
