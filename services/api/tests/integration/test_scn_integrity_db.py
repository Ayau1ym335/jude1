"""IT-FN-SCN-05: the integrity report end to end on Postgres (TSK-SCN-05-J; FR-013, FR-171;
TC-FR-013, TC-FR-171).

upload -> parse -> case and unit confirmation -> scan_mm: its completion queues
``scan.integrity.v1`` (FN-SCN-04 step 3) -> the worker measures it -> the completion stores the
report and emits ``scan.integrity_reported`` (FN-SCN-05 as amended 2026-12-10). Synthetic
fixtures only (T4).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.scn import integrity, parse, size_check, units
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d1")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d2")
CASE = "J-00000066"
DIGEST = "sha256:" + "9" * 64
T4 = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T4" / "format_set"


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


def mm_scan(url: str, store: Any) -> str:
    """A scan confirmed in cm; the mm completion queues the integrity report."""
    scan_id = parsed_scan(url, store)
    r = api(url, store).post(f"/api/v1/scans/{scan_id}/confirm-unit", json={"unit": "mm"},
                             headers=idem())  # fmt: skip
    assert r.status_code == 202, r.text
    assert work(url, store) == ("succeeded", "applied")  # scan.to_mm.v1
    return scan_id


def drain(url: str, store: Any, jobs: int = 2) -> None:
    """Run the jobs the mm completion queued (integrity report and size check, in either order:
    they share their creation time)."""
    for _ in range(jobs):
        work(url, store)


def completion_of(url: str, job_id: str) -> tuple[str, str | None]:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT status, completion FROM ops.job WHERE id = %s",
                        (job_id,)).fetchone()  # fmt: skip
    assert row is not None
    return str(row[0]), row[1]


def view(url: str, store: Any, scan_id: str) -> dict[str, Any]:
    r = api(url, store, "clinic_admin").get(f"/api/v1/scans/{scan_id}/integrity-report")
    assert r.status_code == 200, r.text
    return dict(r.json())


def events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.integrity_reported' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def test_the_mm_scan_is_measured_and_the_report_recorded(url: str, store: Any) -> None:
    scan_id = mm_scan(url, store)
    pending = view(url, store, scan_id)
    assert (pending["state"], pending["report"]) == ("pending", None) and pending["job_id"]
    drain(url, store)
    assert completion_of(url, pending["job_id"]) == ("succeeded", "applied")
    done = view(url, store, scan_id)
    assert done["state"] == "reported" and done["reason_code"] is None
    rep = done["report"]
    assert (rep["triangles"], rep["vertices"], rep["components"]) == (320, 162, 1)
    assert (rep["self_intersecting_pairs"], rep["boundary_loops"], rep["degenerate_faces"]) == (
        0, 0, 0)  # fmt: skip
    assert rep["watertight"] is True and rep["orientation_consistent"] is True
    assert rep["kernel_version"] and len(rep["bbox_mm"]) == 3
    (event,) = events(url)
    assert event["outcome"] == "reported" and event["triangles"] == 320
    assert (
        event["self_intersecting_pairs"] == 0 and event["kernel_version"] == rep["kernel_version"]
    )


def test_without_a_budget_the_report_fails_and_says_why(
    url: str, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JUDE_SELF_INTERSECTION_MAX_PAIRS")
    scan_id = mm_scan(url, store)
    drain(url, store)
    v = view(url, store, scan_id)
    assert completion_of(url, v["job_id"]) == ("failed", "applied")
    assert (v["state"], v["reason_code"], v["report"]) == ("failed", "PARAM_NOT_SET", None)
    assert events(url) == [{"outcome": "failed", "reason_code": "PARAM_NOT_SET"}]


def test_over_the_budget_is_never_reported_as_zero(
    url: str, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JUDE_SELF_INTERSECTION_MAX_PAIRS", "1")
    scan_id = mm_scan(url, store)
    drain(url, store)
    v = view(url, store, scan_id)
    assert (v["state"], v["reason_code"]) == ("failed", "SELF_INTERSECTION_TIMEOUT")
    assert events(url)[0] == {"outcome": "failed", "reason_code": "SELF_INTERSECTION_TIMEOUT"}


def test_only_the_current_job_applies(url: str, store: Any) -> None:
    scan_id = mm_scan(url, store)
    with psycopg.connect(url) as c:  # a newer report was queued meanwhile
        row = c.execute("SELECT mm_sha, integrity_job_id FROM geometry.scan WHERE id = %s",
                        (scan_id,)).fetchone()  # fmt: skip
        assert row is not None
    with role_conn(url) as c, c.transaction():
        newer = integrity.enqueue_integrity(c, scan_id=scan_id, case_id=CASE,
                                            mm_sha=row[0].strip(), requested_by=TECH)  # fmt: skip
    assert newer != row[1]
    drain(url, store, jobs=3)  # the first report, the size check, the newer report
    assert completion_of(url, str(row[1])) == ("succeeded", "superseded_result")
    assert completion_of(url, str(newer)) == ("succeeded", "applied")
    assert view(url, store, scan_id)["state"] == "reported" and len(events(url)) == 1


def test_before_the_mm_scan_there_is_no_report(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    expected = {"scan_id": scan_id, "case_id": CASE, "state": "none", "job_id": None,
                "report": None, "reason_code": None}  # fmt: skip
    assert view(url, store, scan_id) == expected
    r = api(url, store).get(f"/api/v1/scans/{uuid.uuid4()}/integrity-report")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
