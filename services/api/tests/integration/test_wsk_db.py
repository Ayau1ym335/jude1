"""ST-WSK-01: the walking skeleton through every layer, on Postgres (XC-WSK-01; IDR-31).

Completion criterion: phantom T2 goes through in CI; the exported STL re-reads within 1e-4 mm;
test_only artefacts cannot be promoted (FN-CFG-07 stub).

API (dev routes) -> job queue -> worker (sandbox contract, blob I/O) -> completion handler ->
artifacts, design version state machine, approval bound to (version, geometry_sha), export,
audit chain; the viewer's display LOD and every download go through the product routes.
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

from jude_api.domain.uix import display
from jude_api.domain.wsk import pipeline
from jude_api.domain.wsk.routes import completion_handlers
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_kernel.core import decode_mesh
from jude_kernel.core.tolerances import FILE_FIDELITY_MM
from jude_kernel.k01_io import detect_bytes, parse_stl
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

USER = uuid.UUID("00000000-0000-4000-8000-0000000000d7")
DIGEST = "sha256:" + "e" * 64
T2 = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T2" / "cap_planar_z-20"
DEV = "/api/v1/dev/wsk"


@contextmanager
def role_conn(url: str, role: str = "app_rw") -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute(f"SET ROLE {role}")
        c.commit()
        yield c


@pytest.fixture
def url(migrated_url: str, seed_user: Callable[..., None]) -> Iterator[str]:
    seed_user(migrated_url, USER)
    yield migrated_url


def client(url: str, store: Any) -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={}, test_only_routes=True)

    def db() -> Iterator[psycopg.Connection[Any]]:
        with role_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=USER, role="technician", session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[deps.case_access] = lambda: lambda w, case_id: True
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    app.dependency_overrides[display.budget_dependency] = lambda: pipeline.TEST_CONFIG["display"][
        "faces"
    ]
    return TestClient(app, raise_server_exceptions=False)


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def work(url: str, store: Any) -> None:
    """One worker iteration, then the completion handler: as the deployed services do."""
    with role_conn(url, "worker_rw") as c:
        handlers = make_handlers(DIGEST, test_only_jobs=True)
        assert Worker(c, "w1", handlers, InlineExecutor(), 60.0, store=store).run_once() == (
            "succeeded"
        )
    with role_conn(url) as c:
        done = completion.complete_one(c, completion_handlers(), lambda: datetime.now(UTC))
        assert done is not None and done[1] == "applied"


def events(url: str, case_id: str) -> list[str]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT type FROM audit.audit_event WHERE case_id = %s ORDER BY seq", (case_id,)
        ).fetchall()
    return [r[0] for r in rows]


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_phantom_to_exported_stl(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    phantom = (T2 / "mesh.stl").read_bytes()

    # 1. upload -> prepare job (import, mm, test-only frame, closure, validity, LOD)
    r = api.post(f"{DEV}/runs", content=phantom, headers={
        **key(), "Content-Type": "application/octet-stream"})  # fmt: skip
    assert r.status_code == 202, r.text
    case_id, job_id = r.json()["case_id"], r.json()["job_id"]
    assert api.get(f"/api/v1/jobs/{job_id}").json()["status"] == "queued"
    work(url, store)
    run = api.get(f"{DEV}/runs/{case_id}").json()
    assert run["scan"]["status"] == "parsed"
    assert run["version"]["status"] == "saved" and run["version"]["number"] == 1
    arts = run["artifacts"]
    assert {"scan_mm", "positive", "display_lod"} <= set(arts)

    # 2. the viewer shows the positive's LOD, through FN-UIX-02 and FN-BLB-02
    lod = api.get(f"/api/v1/cases/{case_id}/artifacts/{arts['positive']}/display-lod")
    assert lod.status_code == 200, lod.text
    assert lod.json()["sha256"] == arts["display_lod"]
    assert api.get(lod.json()["href"]).status_code == 200

    # 3. a minimal approval bound to (version, geometry_sha)
    version_id = run["version"]["id"]
    a = api.post(f"{DEV}/versions/{version_id}/approve", headers=key())
    assert a.status_code == 201, a.text
    assert a.json()["geometry_sha"] == run["version"]["geometry_sha"]
    approval_id = a.json()["approval_id"]

    # 4. export job -> STL + manifest, re-import checked in the worker
    e = api.post(f"{DEV}/approvals/{approval_id}/export", headers=key())
    assert e.status_code == 202, e.text
    work(url, store)
    run = api.get(f"{DEV}/runs/{case_id}").json()
    exp = run["export"]
    assert exp["reimport_passed"] is True and exp["released"] is False
    assert exp["reimport_max_dev_mm"] <= exp["reimport_tolerance_mm"] == FILE_FIDELITY_MM

    # 5. download through FN-BLB-02 and re-read independently: within 1e-4 mm of the positive
    stl = api.get(f"/api/v1/blobs/{exp['stl_sha']}")
    assert stl.status_code == 200 and stl.headers["etag"] == f'"{exp["stl_sha"]}"'
    fmt = detect_bytes(stl.content).format
    assert fmt is not None
    soup = parse_stl(stl.content, fmt, max_faces=10**6).soup
    positive = decode_mesh(store.get(arts["positive"]))
    assert soup is not None and soup.shape == (3 * positive.n_faces, 3)
    corners = positive.V[positive.F].reshape(-1, 3)  # identity export frame (test fixture)
    assert float(np.max(np.abs(soup - corners))) <= FILE_FIDELITY_MM
    manifest = api.get(f"/api/v1/blobs/{exp['manifest_sha']}").json()
    assert manifest["files"][0]["sha256"] == exp["stl_sha"]
    assert manifest["approval"]["geometry_sha256"] == run["version"]["geometry_sha"]

    logged = events(url, case_id)
    reads = {"blob.read", "export.downloaded"}  # FN-AUD-02 read events
    changes = [t for t in logged if t not in reads]
    assert changes == [
        "case.created",
        "scan.uploaded",
        "design.regenerated",
        "design.approved",
        "export.created",
    ]
    assert logged.count("blob.read") == 1  # the display LOD
    assert logged.count("export.downloaded") == 2  # the STL and the manifest


def test_completion_criterion_test_only_work_is_never_released(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    r = api.post(f"{DEV}/runs", content=(T2 / "mesh.stl").read_bytes(),
                 headers={**key(), "Content-Type": "application/octet-stream"})  # fmt: skip
    case_id = r.json()["case_id"]
    work(url, store)
    version_id = api.get(f"{DEV}/runs/{case_id}").json()["version"]["id"]
    approval_id = api.post(f"{DEV}/versions/{version_id}/approve", headers=key()).json()[
        "approval_id"
    ]
    api.post(f"{DEV}/approvals/{approval_id}/export", headers=key())
    work(url, store)
    with role_conn(url) as c, pytest.raises(psycopg.errors.RaiseException, match="TEST_ONLY_VALUE"):
        c.execute("UPDATE governance.export SET released = true WHERE approval_id = %s",
                  (approval_id,))  # fmt: skip
    with role_conn(url) as c:
        config_safety.check_no_test_only_in_production(c, "test")  # a test stack may hold it
        with pytest.raises(config_safety.ConfigSafetyError, match="CONFIG_TEST_VALUE_IN_PROD"):
            config_safety.check_no_test_only_in_production(c, "production")


# --- the rest of the stub ------------------------------------------------------------------------


def test_routes_and_jobs_exist_only_in_a_test_environment(url: str) -> None:
    production_app = create_app(db_check=lambda: None, readiness_checks={})
    assert not [r for r in production_app.routes if getattr(r, "path", "").startswith(DEV)]
    assert set(make_handlers(DIGEST)) == {
        "display.lod.v1",
        "scan.parse.v1",
        "scan.to_mm.v1",
        "scan.gate.v1",
        "scan.integrity.v1",
        "scan.size_check.v1",
        "scan.cleanup.v1",
        "uix.select.v1",
    }
    assert {"wsk.prepare.v1", "wsk.export.v1"} <= set(make_handlers(DIGEST, test_only_jobs=True))
    for value in ("", "prod", "dev"):
        with pytest.raises(config_safety.ConfigSafetyError):
            config_safety.environment_from_env({"JUDE_ENVIRONMENT": value})
    assert config_safety.environment_from_env({"JUDE_ENVIRONMENT": "production"}) == "production"


def test_approval_needs_a_saved_valid_version(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    r = api.post(f"{DEV}/runs", content=(T2 / "mesh.stl").read_bytes(),
                 headers={**key(), "Content-Type": "application/octet-stream"})  # fmt: skip
    case_id = r.json()["case_id"]
    work(url, store)
    version_id = api.get(f"{DEV}/runs/{case_id}").json()["version"]["id"]
    assert api.post(f"{DEV}/versions/{version_id}/approve", headers=key()).status_code == 201
    again = api.post(f"{DEV}/versions/{version_id}/approve", headers=key())
    assert (again.status_code, again.json()["error"]) == (409, "ILLEGAL_STATE")
    missing = api.post(f"{DEV}/versions/{uuid.uuid4()}/approve", headers=key())
    assert missing.json()["error"] == "NOT_FOUND"
    empty = api.post(f"{DEV}/runs", content=b"",
                     headers={**key(), "Content-Type": "application/octet-stream"})  # fmt: skip
    assert (empty.status_code, empty.json()["error"]) == (422, "REQUEST_INVALID")


def test_an_open_scan_that_cannot_close_is_recorded_as_a_failed_regeneration(
    url: str, tmp_path: Path
) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    hole = (T2.parent / "cap_with_top_hole" / "mesh.stl").read_bytes()
    r = api.post(f"{DEV}/runs", content=hole,
                 headers={**key(), "Content-Type": "application/octet-stream"})  # fmt: skip
    case_id = r.json()["case_id"]
    with role_conn(url, "worker_rw") as c:
        w = Worker(c, "w1", make_handlers(DIGEST, test_only_jobs=True), InlineExecutor(), 60.0,
                   store=store)  # fmt: skip
        assert w.run_once() == "failed"
    with role_conn(url) as c:
        done = completion.complete_one(c, completion_handlers(), lambda: datetime.now(UTC))
        assert done is not None and done[1] == "applied"
    run = api.get(f"{DEV}/runs/{case_id}").json()
    assert run["version"] is None and "positive" not in run["artifacts"]
    assert events(url, case_id)[-1] == "design.regeneration_failed"
    job = api.get(f"/api/v1/jobs/{r.json()['job_id']}").json()
    assert job["error_code"] == "OP_REJECTED_OPEN_BOUNDARY"


def test_completion_criterion_cfg02_controlled_change_requires_reapproval_before_export(
    url: str, tmp_path: Path
) -> None:
    """FN-CFG-02 / FR-141 (rule G-07, export gate E4): after a controlled change is published,
    exporting a design approved under the older version answers REAPPROVAL_REQUIRED."""
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    r = api.post(f"{DEV}/runs", content=(T2 / "mesh.stl").read_bytes(),
                 headers={**key(), "Content-Type": "application/octet-stream"})  # fmt: skip
    case_id = r.json()["case_id"]
    work(url, store)
    version_id = api.get(f"{DEV}/runs/{case_id}").json()["version"]["id"]
    approval_id = api.post(f"{DEV}/versions/{version_id}/approve", headers=key()).json()[
        "approval_id"
    ]
    draft = api.post("/api/v1/config/draft", json={"test_only": True}, headers=key())
    assert draft.status_code == 201, draft.text
    edit = api.put("/api/v1/config/draft/sections/reimport_tolerance_mm", json={"value": 0.0001},
                   headers={**key(), "If-Match": '"1"'})  # fmt: skip
    assert edit.status_code == 200, edit.text
    pub = api.post("/api/v1/config/draft/publish", json={}, headers={**key(), "If-Match": '"2"'})
    assert pub.status_code == 201 and pub.json()["controlled"] is True
    assert pub.json()["reapproval_flagged"] >= 1
    refused = api.post(f"{DEV}/approvals/{approval_id}/export", headers=key())
    assert (refused.status_code, refused.json()["error"]) == (409, "REAPPROVAL_REQUIRED")
