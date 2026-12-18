"""IT-FN-IAM-06: the quarterly account review on Postgres (TSK-IAM-06-O; SEC-19, SD-10;
TC-SEC-19).

Completion criterion: a review record exists per quarter; the status is overdue (banner) once
more than 92 days have passed since the last review, or while there has been none. A review
snapshots the active accounts with their last sign-in and is audited as users.reviewed.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.iam import bootstrap
from jude_api.domain.iam.login import hash_password
from jude_api.domain.iam.routes import AUTH_PREFIX
from jude_api.main import create_app
from jude_api.platform import deps

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery staple"  # noqa: S105 - test credential
REVIEWS = "/api/v1/users/reviews"
T0 = datetime(2026, 9, 1, 8, 0, tzinfo=UTC)


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


def add(url: str, login: str, role: str, *, active: bool = True) -> uuid.UUID:
    with psycopg.connect(url) as c:
        row = c.execute(
            'INSERT INTO governance."user" (login, display_name, role, password_hash, active)'
            " VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (login, f"Test {login}", role, hash_password(PASSWORD), active),
        ).fetchone()
        assert row is not None
        return uuid.UUID(str(row[0]))


@pytest.fixture
def url(empty_db_url: str) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    add(empty_db_url, "admin1", "clinic_admin")
    add(empty_db_url, "tech1", "technician")
    add(empty_db_url, "gone1", "technician", active=False)
    return empty_db_url


def session(url: str, login: str, at: datetime) -> TestClient:
    app: FastAPI = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.clock] = lambda: lambda: at
    api = TestClient(app, base_url="https://testserver")
    r = api.post(f"{AUTH_PREFIX}/login", json={"login": login, "password": PASSWORD})
    assert r.status_code == 200, r.text
    api.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return api


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'users.reviewed' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def test_completion_criterion_overdue_until_reviewed_and_again_after_92_days(url: str) -> None:
    admin = session(url, "admin1", T0)
    status = admin.get(REVIEWS).json()["status"]
    assert status == {"last_reviewed_at": None, "days_since": None, "overdue": True,
                      "overdue_after_days": 92}  # fmt: skip
    r = admin.post(REVIEWS, json={"comment": " Q3 review "}, headers=key())
    assert r.status_code == 201, r.text
    assert admin.get(REVIEWS).json()["status"]["overdue"] is False
    # 92 whole days later: still within the quarter's grace; the 93rd day: overdue
    on_day_92 = session(url, "admin1", T0 + timedelta(days=92, hours=23))
    assert on_day_92.get(REVIEWS).json()["status"] | {"last_reviewed_at": None} == {
        "last_reviewed_at": None,
        "days_since": 92,
        "overdue": False,
        "overdue_after_days": 92,
    }
    late = session(url, "admin1", T0 + timedelta(days=93))
    status = late.get(REVIEWS).json()["status"]
    assert (status["days_since"], status["overdue"]) == (93, True)
    assert late.post(REVIEWS, json={}, headers=key()).status_code == 201
    listing = late.get(REVIEWS).json()
    assert listing["status"]["overdue"] is False
    assert [x["comment"] for x in listing["reviews"]] == [None, "Q3 review"]  # newest first


def test_a_review_snapshots_the_active_accounts_with_their_last_sign_in(url: str) -> None:
    session(url, "tech1", T0 - timedelta(days=3))  # tech1 signed in three days earlier
    admin = session(url, "admin1", T0)
    review = admin.post(REVIEWS, json={}, headers=key()).json()
    users = {u["login"]: u for u in review["users"]}
    assert set(users) == {"admin1", "tech1"}  # the deactivated account is not under review
    assert users["tech1"]["role"] == "technician"
    assert datetime.fromisoformat(users["tech1"]["last_login_at"]) == T0 - timedelta(days=3)
    assert datetime.fromisoformat(users["admin1"]["last_login_at"]) == T0
    assert review["reviewer"] == users["admin1"]["id"]
    assert events(url) == [{"review_id": review["review_id"], "accounts": 2}]
    assert "tech1" not in str(events(url))  # logins and names stay out of the audit summary


def test_a_retry_records_one_review(url: str) -> None:
    admin = session(url, "admin1", T0)
    k = key()
    first = admin.post(REVIEWS, json={"comment": "x"}, headers=k)
    again = admin.post(REVIEWS, json={"comment": "x"}, headers=k)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    assert len(admin.get(REVIEWS).json()["reviews"]) == 1 and len(events(url)) == 1


def test_only_a_clinic_admin_reviews_and_records_are_immutable(url: str) -> None:
    tech = session(url, "tech1", T0)
    assert tech.get(REVIEWS).status_code == 403
    assert tech.post(REVIEWS, json={}, headers=key()).status_code == 403
    session(url, "admin1", T0).post(REVIEWS, json={}, headers=key())
    with app_conn(url) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE governance.account_review SET comment = 'changed'")
    with app_conn(url) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("DELETE FROM governance.account_review")


def test_a_comment_is_at_most_500_characters(url: str) -> None:
    admin = session(url, "admin1", T0)
    assert admin.post(REVIEWS, json={"comment": "я" * 501}, headers=key()).status_code == 422
    assert admin.post(REVIEWS, json={"comment": "я" * 500}, headers=key()).status_code == 201


def test_the_cli_prints_a_stored_review_as_the_record_to_sign(
    url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JUDE_DATABASE_URL", url)
    assert bootstrap.main(["account-review-record"]) == 1
    assert "no such account review" in capsys.readouterr().err
    admin = session(url, "admin1", T0)
    first = admin.post(REVIEWS, json={"comment": "first"}, headers=key()).json()
    later = session(url, "admin1", T0 + timedelta(days=1))
    latest = later.post(REVIEWS, json={"comment": "second"}, headers=key()).json()

    assert bootstrap.main(["account-review-record"]) == 0  # the latest by default
    out = capsys.readouterr().out
    assert f"| Review id | {latest['review_id']} |" in out and "| Comment | second |" in out
    assert "| Reviewer | Test admin1 (" in out and "| tech1 | Test tech1 | technician |" in out
    assert bootstrap.main(["account-review-record", "--review", first["review_id"]]) == 0
    assert "| Comment | first |" in capsys.readouterr().out
    assert bootstrap.main(["account-review-record", "--review", str(uuid.uuid4())]) == 1
