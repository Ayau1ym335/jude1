"""IT-FN-SCN-08: the plausible head-size check end to end on Postgres (TSK-SCN-08-J; FR-012;
IDR-24).

upload -> parse -> case and unit confirmation -> scan_mm: its completion queues
``scan.size_check.v1`` with the active configuration's plausible range -> the worker compares
the sorted extents -> the completion stores the outcome and emits ``scan.size_checked``.
Completion criterion: a mesh scaled x10 (confirmed in cm) triggers the warning. The range used
here is a test-only configuration (FN-CFG-07); no range lives in code. Synthetic fixtures (T4).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.cfg.schema import empty_document
from jude_api.domain.scn import gate, integrity, parse, size_check, units
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d5")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d6")
CASE = "J-00000067"
DIGEST = "sha256:" + "7" * 64
T4 = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T4" / "format_set"
RANGE = {"min": [100.0, 100.0, 100.0], "max": [200.0, 200.0, 200.0]}  # test-only


@contextmanager
def role_conn(url: str, role: str = "app_rw") -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute(f"SET ROLE {role}")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, TECH))  # fmt: skip
        c.execute(
            "INSERT INTO clinical.consent_ref (case_id, version, reference, document_date, scopes,"
            " created_by) VALUES (%s, 1, 'SOGL-1', '2026-11-30', '{care}', %s)",
            (CASE, TECH),
        )
    monkeypatch.setenv("JUDE_UPLOAD_MAX_BYTES", str(1 << 22))
    monkeypatch.setenv("JUDE_MAX_FACES", "1000")
    monkeypatch.setenv("JUDE_SELF_INTERSECTION_MAX_PAIRS", "1000000")
    return empty_db_url


@pytest.fixture
def store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path)


def api(url: str, store: Any, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with role_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    return TestClient(app, raise_server_exceptions=False)


def idem() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def work(url: str, store: Any) -> tuple[str, str]:
    """One worker iteration (production handlers), then the API's completion handler."""
    with role_conn(url, "worker_rw") as c:
        outcome = Worker(c, "w1", make_handlers(DIGEST), InlineExecutor(), 60.0,
                         store=store).run_once()  # fmt: skip
    handlers = {
        **parse.completion_handlers(),
        **units.completion_handlers(),
        **integrity.completion_handlers(),
        **size_check.completion_handlers(),
        **gate.completion_handlers(),
    }
    with role_conn(url) as c:
        done = completion.complete_one(c, handlers, lambda: datetime.now(UTC))
    assert done is not None
    return str(outcome), done[1]


def parsed_scan(url: str, store: Any, *, confirm_case: bool = True) -> str:
    data = (T4 / "sphere_binary.stl").read_bytes()
    r = api(url, store).post(f"/api/v1/cases/{CASE}/scans", params={"file_name": "head.stl"},
                             content=data, headers={**idem(),
                             "Content-Type": "application/octet-stream"})  # fmt: skip
    assert r.status_code == 202, r.text
    assert work(url, store) == ("succeeded", "applied")
    scan_id = str(r.json()["scan_id"])
    if confirm_case:
        c = api(url, store).post(f"/api/v1/scans/{scan_id}/confirm-case", json={"confirm": True},
                                 headers=idem())  # fmt: skip
        assert c.status_code == 200, c.text
    return scan_id


def mm_scan(url: str, store: Any, unit: str = "mm") -> str:
    """A scan confirmed in ``unit``; the mm completion queues the size check."""
    scan_id = parsed_scan(url, store)
    r = api(url, store).post(f"/api/v1/scans/{scan_id}/confirm-unit", json={"unit": unit},
                             headers=idem())  # fmt: skip
    assert r.status_code == 202, r.text
    assert work(url, store) == ("succeeded", "applied")  # scan.to_mm.v1
    return scan_id


def configure(url: str, plausible: Any) -> None:
    doc = empty_document(test_only=True)  # every other section NOT_SET
    doc["sections"]["plausible_bbox_mm"] = plausible
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (7, %s, true, 'active', false, %s)""",
                  (Jsonb(doc), ADMIN))  # fmt: skip


def checked(url: str, store: Any, unit: str = "mm") -> dict[str, Any]:
    scan_id = mm_scan(url, store, unit)
    # the mm completion queued the integrity report and the size check; the integrity
    # completion queues the quality gate (FN-SCN-06): run all three
    for _ in range(3):
        assert work(url, store)[1] == "applied"
    r = api(url, store, "clinic_admin").get(f"/api/v1/scans/{scan_id}/size-check")
    assert r.status_code == 200, r.text
    return dict(r.json())


def events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.size_checked' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def test_completion_criterion_a_mesh_scaled_by_ten_triggers_the_warning(
    url: str, store: Any
) -> None:
    configure(url, RANGE)
    ok = checked(url, store, "mm")  # the T4 sphere: 150 mm across
    assert (ok["state"], ok["config_version"]) == ("within", 7)
    assert all(149.0 < e <= 150.0 for e in ok["extents_mm"])
    wrong = checked(url, store, "cm")  # the same file read as cm: 1500 mm across
    assert wrong["state"] == "outside" and wrong["range_mm"] == RANGE
    assert all(1490.0 < e <= 1500.0 for e in wrong["extents_mm"])
    assert [e["outcome"] for e in events(url)] == ["within", "outside"]
    assert events(url)[1]["range_mm"] == RANGE and events(url)[1]["config_version"] == 7


def test_an_unset_range_is_a_notice(url: str, store: Any) -> None:
    v = checked(url, store, "cm")
    assert (v["state"], v["range_mm"], v["config_version"]) == ("not_configured", None, None)
    assert events(url)[0]["outcome"] == "not_configured"


def test_before_the_mm_scan_there_is_no_check(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    r0 = api(url, store).get(f"/api/v1/scans/{scan_id}/size-check")
    assert r0.status_code == 200, r0.text
    v = r0.json()
    assert (v["state"], v["job_id"], v["extents_mm"]) == ("none", None, None)
    r = api(url, store).get(f"/api/v1/scans/{uuid.uuid4()}/size-check")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")


def test_only_the_current_check_applies(url: str, store: Any) -> None:
    configure(url, RANGE)
    scan_id = mm_scan(url, store)
    with psycopg.connect(url) as c:
        row = c.execute("SELECT mm_sha, size_check_job_id FROM geometry.scan WHERE id = %s",
                        (scan_id,)).fetchone()  # fmt: skip
    assert row is not None
    with role_conn(url) as c, c.transaction():
        newer = size_check.enqueue_size_check(c, scan_id=scan_id, case_id=CASE,
                                              mm_sha=row[0].strip(), requested_by=TECH)  # fmt: skip
    for _ in range(4):  # the integrity report, the first check, the newer check, the gate
        work(url, store)
    with psycopg.connect(url) as c:
        rows = c.execute("SELECT id::text, completion FROM ops.job WHERE id = ANY(%s)",
                         ([row[1], newer],)).fetchall()  # fmt: skip
    done: dict[str, str] = {str(r[0]): str(r[1]) for r in rows}
    assert done == {str(row[1]): "superseded_result", str(newer): "applied"}
    assert len(events(url)) == 1
