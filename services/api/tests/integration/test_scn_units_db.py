"""IT-FN-SCN-04: confirm the length unit and make the scan in mm, on Postgres (TSK-SCN-04-B;
FR-012, SAF-04; ALG-30; TC-FR-012, TC-SAF-04).

The whole path as deployed: upload -> parse job -> case confirmation -> unit statement ->
``scan.to_mm.v1`` in the worker -> completion in the API.

Completion criteria: with the unit unconfirmed, geometry steps are refused by the API
(UNIT_NOT_CONFIRMED, the gate landmark, measurement and design calls use); the x10 / x25.4 /
x1000 conversions are exact; the confirmation is logged (one ``scan.unit_confirmed`` event).
Synthetic fixtures only (T4).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import numpy as np
import psycopg
import pytest

from jude_api.domain.scn import parse, units
from jude_api.domain.scn.units import ToMmCompletion, ensure_unit_confirmed
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_api.platform.completion import FinishedJob
from jude_api.platform.errors import ApiError
from jude_kernel.core import decode_mesh
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000f1")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000f2")
CASE = "J-00000061"
DIGEST = "sha256:" + "d" * 64
T4 = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T4" / "format_set"
FACTORS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4}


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
    handlers = {**parse.completion_handlers(), **units.completion_handlers()}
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


def state(url: str, store: Any, scan_id: str) -> dict[str, Any]:
    r = api(url, store, "clinic_admin").get(f"/api/v1/scans/{scan_id}/unit")
    assert r.status_code == 200, r.text
    return dict(r.json())


def confirm(url: str, store: Any, scan_id: str, unit: Any, role: str = "technician") -> Any:
    return api(url, store, role).post(f"/api/v1/scans/{scan_id}/confirm-unit",
                                      json={"unit": unit}, headers=idem())  # fmt: skip


def gate(url: str, scan_id: str) -> str | None:
    with role_conn(url) as c:
        try:
            ensure_unit_confirmed(c, uuid.UUID(scan_id))
        except ApiError as e:
            return e.code
    return None


def unit_events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT e.user_id, s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.unit_confirmed' ORDER BY e.seq"
        ).fetchall()
    return [{"user_id": r[0], **r[1]} for r in rows]


def jobs(url: str) -> int:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT count(*) FROM ops.job WHERE type = 'scan.to_mm.v1'").fetchone()
    assert row is not None
    return int(row[0])


# --- completion criteria -------------------------------------------------------------------------


@pytest.mark.parametrize("unit", ["mm", "cm", "m", "inch"])
def test_completion_criteria_gate_exact_conversion_and_one_event(
    url: str, store: Any, unit: str
) -> None:
    scan_id = parsed_scan(url, store)
    assert gate(url, scan_id) == "UNIT_NOT_CONFIRMED"  # nothing stated
    r = confirm(url, store, scan_id, unit)
    assert r.status_code == 202, r.text
    assert (r.json()["unit"], r.json()["unit_pending"], r.json()["unit_confirmed"]) == (
        unit, True, False)  # fmt: skip
    assert gate(url, scan_id) == "UNIT_NOT_CONFIRMED"  # stated, mm scan not made yet
    assert unit_events(url) == []

    assert work(url, store) == ("succeeded", "applied")
    assert gate(url, scan_id) is None
    view = state(url, store, scan_id)
    assert (view["status"], view["unit"], view["unit_pending"], view["unit_confirmed"]) == (
        "unit_confirmed", unit, False, True)  # fmt: skip
    assert view["unit_confirmed_by"] == str(TECH) and view["unit_confirmed_at"]

    source = decode_mesh(store.get(view["import_sha"]))
    mm = decode_mesh(store.get(view["mm_sha"]))
    assert mm.V.tobytes() == (source.V * np.float64(FACTORS[unit])).tobytes()  # exact
    assert np.array_equal(mm.F, source.F) and mm.frame.value == "F_scan"
    with psycopg.connect(url) as c:
        art = c.execute("SELECT kind, frame, units, parent_shas FROM data.artifact"
                        " WHERE sha256 = %s", (view["mm_sha"],)).fetchone()  # fmt: skip
    assert art is not None and art[:3] == ("scan_mm", "F_scan", "mm")
    assert [p.strip() for p in art[3]] == [view["import_sha"]]

    (event,) = unit_events(url)
    assert event == {"user_id": TECH, "unit": unit, "outcome": "confirmed",
                     "factor": FACTORS[unit], "op_type": "units.to_mm", "op_version": 1,
                     "mm_sha": view["mm_sha"]}  # fmt: skip


def test_the_case_association_comes_first(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store, confirm_case=False)
    assert gate(url, scan_id) == "CASE_ASSOC_NOT_CONFIRMED"
    r = confirm(url, store, scan_id, "cm")
    assert (r.status_code, r.json()["error"]) == (409, "CASE_ASSOC_NOT_CONFIRMED")
    assert jobs(url) == 0 and state(url, store, scan_id)["unit"] is None
    assert gate(url, str(uuid.uuid4())) == "NOT_FOUND"


# --- what is shown -------------------------------------------------------------------------------


def test_all_four_candidates_are_shown_and_none_is_chosen(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    view = state(url, store, scan_id)
    assert (view["unit"], view["unit_pending"], view["unit_confirmed"], view["mm_sha"]) == (
        None, False, False, None)  # fmt: skip
    shown = view["candidates"]
    assert [c["unit"] for c in shown] == ["mm", "cm", "m", "inch"]
    base = shown[0]["extents_mm"]
    assert base == sorted(base, reverse=True) and min(base) > 0
    for c in shown:
        assert c["extents_mm"] == [e * FACTORS[c["unit"]] for e in base]


# --- restating, refusals, failure ----------------------------------------------------------------


def test_the_same_unit_again_changes_nothing_a_different_one_is_refused(
    url: str, store: Any
) -> None:
    scan_id = parsed_scan(url, store)
    first = confirm(url, store, scan_id, "cm")
    again = confirm(url, store, scan_id, "cm")
    assert first.status_code == again.status_code == 202 and first.json() == again.json()
    assert jobs(url) == 1
    other = confirm(url, store, scan_id, "mm")
    assert (other.status_code, other.json()["error"]) == (409, "ILLEGAL_STATE")
    assert [g["detail"] for g in other.json()["gates"]] == ["unit cm pending"]
    work(url, store)
    other = confirm(url, store, scan_id, "inch")
    assert [g["detail"] for g in other.json()["gates"]] == ["unit cm confirmed"]
    assert confirm(url, store, scan_id, "cm").status_code == 202
    assert jobs(url) == 1 and len(unit_events(url)) == 1


def test_roles_bad_units_and_unknown_scans(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    r = confirm(url, store, scan_id, "cm", role="clinic_admin")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    for bad in ("ft", None, "MM", ""):
        r = confirm(url, store, scan_id, bad)
        assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID"), bad
    r = confirm(url, store, str(uuid.uuid4()), "cm")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert jobs(url) == 0


def test_only_a_parsed_scan_takes_a_unit(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    with psycopg.connect(url) as c:
        c.execute("UPDATE geometry.scan SET status = 'rejected', import_sha = NULL,"
                  " reject_reason = 'FILE_UNREADABLE' WHERE id = %s", (scan_id,))  # fmt: skip
    r = confirm(url, store, scan_id, "cm")
    assert (r.status_code, r.json()["error"]) == (409, "ILLEGAL_STATE")
    assert [g["detail"] for g in r.json()["gates"]] == ["scan rejected"]


def test_an_archived_case_takes_no_unit(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now()""", (ADMIN,))  # fmt: skip
    r = confirm(url, store, scan_id, "cm")
    assert (r.status_code, r.json()["error"]) == (409, "CASE_ARCHIVED")


def test_a_failed_job_withdraws_the_statement_with_one_event(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    view = confirm(url, store, scan_id, "m").json()
    job = FinishedJob(id=uuid.UUID(view["job_id"]), type="scan.to_mm.v1", status="failed",
                      payload={"inputs": [view["import_sha"]],
                               "params": {"scan_id": scan_id, "unit": "m"}},
                      result=None, error_code="JOB_RESOURCE_LIMIT", requested_by=TECH,
                      case_id=CASE)  # fmt: skip
    handler = ToMmCompletion()
    with role_conn(url) as c:
        assert handler.inputs_current(job, c)
        event = handler.apply(job, c)
    assert event.type == "scan.unit_confirmed"
    assert event.summary_after == {"unit": "m", "outcome": "failed",
                                   "reason": "JOB_RESOURCE_LIMIT"}  # fmt: skip
    after = state(url, store, scan_id)
    assert (after["unit"], after["job_id"], after["status"]) == (None, None, "parsed")
    assert gate(url, scan_id) == "UNIT_NOT_CONFIRMED"
    with role_conn(url) as c:
        assert not handler.inputs_current(job, c)  # the withdrawn job's result no longer applies
    assert confirm(url, store, scan_id, "mm").status_code == 202  # the unit can be stated again


def test_a_completed_job_does_not_apply_twice(url: str, store: Any) -> None:
    scan_id = parsed_scan(url, store)
    view = confirm(url, store, scan_id, "cm").json()
    work(url, store)
    job = FinishedJob(id=uuid.UUID(view["job_id"]), type="scan.to_mm.v1", status="succeeded",
                      payload={"inputs": [view["import_sha"]],
                               "params": {"scan_id": scan_id, "unit": "cm"}},
                      result=None, error_code=None, requested_by=TECH, case_id=CASE)  # fmt: skip
    with role_conn(url) as c:
        assert not ToMmCompletion().inputs_current(job, c)  # re-delivered: superseded
    assert len(unit_events(url)) == 1
