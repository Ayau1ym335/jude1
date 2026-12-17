"""IT-FN-SCN-06: the quality gate end to end on Postgres (TSK-SCN-06-J; FR-014, UR-08; DEC-029).

upload -> parse -> case and unit confirmation -> scan_mm -> integrity report: its completion
queues ``scan.gate.v1`` with the report's metrics and the active configuration's quality_gate ->
the worker compares -> the completion stores the result and emits ``scan.gate_evaluated``.
Completion criterion: with test-only thresholds a metric at T passes and at T + 1 unit triggers
the configured action. The synthetic T4 sphere is one closed component. No threshold lives in
code; every one here is a test-only configuration (FN-CFG-07).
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
CASE = "J-00000068"
DIGEST = "sha256:" + "7" * 64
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
    """A scan confirmed in ``unit``; the mm completion queues the integrity report."""
    scan_id = parsed_scan(url, store)
    r = api(url, store).post(f"/api/v1/scans/{scan_id}/confirm-unit", json={"unit": unit},
                             headers=idem())  # fmt: skip
    assert r.status_code == 202, r.text
    assert work(url, store) == ("succeeded", "applied")  # scan.to_mm.v1
    return scan_id


def configure(url: str, quality_gate: Any) -> None:
    doc = empty_document(test_only=True)  # every other section NOT_SET
    doc["sections"]["quality_gate"] = quality_gate
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (9, %s, true, 'active', false, %s)""",
                  (Jsonb(doc), ADMIN))  # fmt: skip


def gated(url: str, store: Any) -> tuple[str, dict[str, Any]]:
    """A scan in mm with its integrity report, size check and gate run (oldest job first)."""
    scan_id = mm_scan(url, store)
    for _ in range(3):  # integrity, size check, then the gate the integrity completion queued
        assert work(url, store)[1] == "applied"
    r = api(url, store, "clinic_admin").get(f"/api/v1/scans/{scan_id}/quality-gate")
    assert r.status_code == 200, r.text
    return scan_id, dict(r.json())


def events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.gate_evaluated' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def rule(metric: str, threshold: float, action: str) -> dict[str, Any]:
    return {"metric": metric, "threshold": threshold, "action": action}


@pytest.mark.parametrize("action", ["block", "warn"])
def test_completion_criterion_at_t_passes_at_t_plus_one_acts(
    url: str, store: Any, action: str
) -> None:
    # the sphere has 1 component: at T = 1 it passes
    configure(url, {"metrics": [rule("components", 1, action)]})
    _, view = gated(url, store)
    assert view["state"] == "pass"
    assert view["config_version"] == 9
    assert view["per_metric"] == [{"metric": "components", "value": 1, "threshold": 1,
                                   "action": action, "result": "pass"}]  # fmt: skip


@pytest.mark.parametrize("action", ["block", "warn"])
def test_one_unit_over_the_threshold_triggers_the_action(url: str, store: Any, action: str) -> None:
    configure(url, {"metrics": [rule("components", 0, action)]})  # 1 = T + 1
    _, view = gated(url, store)
    assert view["state"] == action
    assert view["per_metric"][0]["result"] == action
    assert events(url) == [{"overall": action, "config_version": 9,
                            "results": {"components": action}}]  # fmt: skip


def test_a_closed_mesh_has_no_boundary_perimeter(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("longest_boundary_perimeter_mm", 0, "block"),
                                rule("boundary_edges", 0, "block")]})  # fmt: skip
    _, view = gated(url, store)
    assert view["state"] == "pass"
    assert [m["value"] for m in view["per_metric"]] == [0, 0]


def test_an_unset_gate_is_recorded_as_config_not_set(url: str, store: Any) -> None:
    _, view = gated(url, store)  # no configuration at all
    assert view["state"] == "failed"
    assert view["reason_code"] == "CONFIG_NOT_SET"
    assert view["per_metric"] is None
    assert events(url) == [{"outcome": "failed", "reason_code": "CONFIG_NOT_SET"}]


def test_thresholds_stay_out_of_the_audit_summary(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 5, "warn")]})
    gated(url, store)
    (summary,) = events(url)
    assert "threshold" not in str(summary) and "5" not in str(summary["results"])


def test_before_the_integrity_report_there_is_no_gate(url: str, store: Any) -> None:
    scan_id = mm_scan(url, store)
    view = api(url, store).get(f"/api/v1/scans/{scan_id}/quality-gate")
    assert view.status_code == 200
    assert view.json()["state"] == "none"
    for _ in range(2):  # the integrity report and the size check, in either order
        assert work(url, store)[1] == "applied"
    # the integrity completion queued the gate
    assert api(url, store).get(f"/api/v1/scans/{scan_id}/quality-gate").json()["state"] == (
        "pending"
    )


def test_only_the_current_evaluation_applies(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 1, "warn")]})
    scan_id = mm_scan(url, store)
    for _ in range(2):  # integrity (queues gate job 1) and size check
        assert work(url, store)[1] == "applied"
    with psycopg.connect(url) as c:  # a newer evaluation replaces it before it runs
        c.execute("UPDATE geometry.scan SET gate_job_id = NULL WHERE id = %s", (scan_id,))
    assert work(url, store)[1] != "applied"  # the stale gate result is not applied
    assert events(url) == []
    assert api(url, store).get(f"/api/v1/scans/{scan_id}/quality-gate").json()["state"] == "none"


def test_an_unknown_scan_is_not_found(url: str, store: Any) -> None:
    r = api(url, store).get(f"/api/v1/scans/{uuid.uuid4()}/quality-gate")
    assert r.status_code == 404
