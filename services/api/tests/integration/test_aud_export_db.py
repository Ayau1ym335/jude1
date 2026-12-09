"""IT-FN-AUD-05: export the audit log as CSV on Postgres (TSK-AUD-05-B; FR-122, INT-07, SEC-15;
TC-FR-122, TC-INT-07, TC-SEC-15).

Completion criteria: the CSV parses; Cyrillic is preserved; the row count equals the view
count (FN-AUD-04) for the same filter. The download is logged (audit.exported) before the
bytes are sent.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import csv
from datetime import UTC, datetime, timedelta
import io
import json
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.aud.export import HEADER
from jude_api.main import create_app
from jude_api.platform import aud, deps

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d8")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d9")
T0 = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)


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
        for i in range(8):
            with c.transaction():
                aud.append(c, aud.AuditEvent(
                    "case.created" if i % 2 else "auth.login", ADMIN if i % 2 else TECH,
                    "clinic_admin" if i % 2 else "technician", object_type="case",
                    object_id=f"J-0000000{i}", case_id=f"J-0000000{i % 3}",
                    summary_after={"заметка": f"Событие №{i}, «кавычки»"}),
                    now=T0 + timedelta(minutes=i))  # fmt: skip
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


def table(r: Any) -> list[dict[str, str]]:
    assert r.status_code == 200, r.text
    reader = csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline=""))
    rows = list(reader)
    assert rows[0] == list(HEADER)
    return [dict(zip(HEADER, x, strict=True)) for x in rows[1:]]


FILTERS: list[dict[str, Any]] = [
    {},
    {"type": "case.created"},
    {"user_id": str(TECH)},
    {"case_id": "J-00000001"},
    {"at_from": (T0 + timedelta(minutes=2)).isoformat(),
     "at_to": (T0 + timedelta(minutes=5)).isoformat()},
    {"type": "audit.verified"},
]  # fmt: skip


@pytest.mark.parametrize("params", FILTERS)
def test_completion_criterion_row_count_equals_view_count(url: str, params: dict[str, Any]) -> None:
    api = client(url)
    view = api.get("/api/v1/audit", params={**params, "page_size": 200}).json()
    rows = table(api.get("/api/v1/audit.csv", params=params))
    assert len(rows) == view["total"]
    assert [int(r["seq"]) for r in rows] == [i["seq"] for i in view["items"]]
    assert [r["hash"] for r in rows] == [i["hash"] for i in view["items"]]


def test_completion_criterion_csv_parses_with_cyrillic_preserved(url: str) -> None:
    r = client(url).get("/api/v1/audit.csv", params={"type": "case.created"})
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == 'attachment; filename="audit_log.csv"'
    assert r.headers["cache-control"] == "no-store"
    rows = table(r)
    first = json.loads(rows[0]["summary"])
    assert first["after"] == {"заметка": "Событие №7, «кавычки»"}
    assert "Событие" in r.content.decode("utf-8-sig")  # stored as text, not escapes
    assert rows[0]["at_utc"].endswith("Z") and rows[0]["user_id"] == str(ADMIN)


def test_the_download_is_logged_and_not_in_its_own_file(url: str) -> None:
    api = client(url)
    before = api.get("/api/v1/audit").json()["total"]
    rows = table(api.get("/api/v1/audit.csv", params={"case_id": "J-00000002"}))
    assert all(r["type"] != "audit.exported" for r in rows)
    after = api.get("/api/v1/audit", params={"type": "audit.exported"}).json()
    assert after["total"] == 1
    event = after["items"][0]
    assert (event["user_id"], event["case_id"]) == (str(ADMIN), "J-00000002")
    assert json.loads(event["object_id"]) == {"case_id": "J-00000002"}
    assert api.get("/api/v1/audit").json()["total"] == before + 1


def test_invalid_filters_and_roles(url: str) -> None:
    r = client(url).get("/api/v1/audit.csv", params={"type": "nonsense.type"})
    assert (r.status_code, r.json()["error"]) == (422, "INVALID_FILTER")
    r = client(url, "technician").get("/api/v1/audit.csv")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
