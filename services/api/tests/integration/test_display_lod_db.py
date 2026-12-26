"""IT-FN-UIX-02: display LOD end to end on Postgres (TSK-UIX-02-B).

API enqueues ``display.lod.v1`` for a case mesh → the worker loads the input blob, runs the
handler and stores the jude-mesh/1 output → the owner's completion registers the display_lod
artifact → the viewer reads the LOD's metadata and fetches its bytes through FN-BLB-02.

Completion criterion: a LOD of N triangles is served (at most N faces, decodable, display_only);
everything the viewer gets comes from server responses. Also covered: the budget is never
defaulted (409 CONFIG_NOT_SET), case scope, a LOD is never a LOD source (INV-10), and the
worker's blob failures (missing input → BLOB_MISSING, store outage → retried).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.uix import display
from jude_api.main import create_app
from jude_api.platform import blb, deps
from jude_api.platform.errors import ApiError
from jude_fixtures.geometry import icosphere
from jude_kernel.core import Frame, MeshArrays, encode_mesh
from jude_kernel.k06_ops.display_lod import decode_display_mesh
from jude_platform.blobs import BlobStoreUnavailableError, FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

USER = uuid.UUID("00000000-0000-4000-8000-0000000000c2")
CASE_A, CASE_B = "J-0000CC0A", "J-0000CC0B"
DIGEST = "sha256:" + "cd" * 32
BUDGET = 1_000


@contextmanager
def role_conn(url: str, role: str = "app_rw") -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute(f"SET ROLE {role}")
        c.commit()
        yield c


@pytest.fixture
def url(migrated_url: str, seed_user: Callable[..., None]) -> Iterator[str]:
    seed_user(migrated_url, USER)
    with psycopg.connect(migrated_url) as c:
        for case in (CASE_A, CASE_B):
            c.execute(
                """INSERT INTO clinical."case" (case_id, status, created_by)
                   VALUES (%s, 'active', %s) ON CONFLICT DO NOTHING""",
                (case, USER),
            )
    yield migrated_url
    with psycopg.connect(migrated_url) as c:
        c.execute("DELETE FROM ops.job")
        c.execute("DELETE FROM data.artifact")


def source(url: str, store: FilesystemBlobStore, case: str = CASE_A, level: int = 4) -> str:
    v, f = icosphere(level, 75.0)
    data = encode_mesh(MeshArrays.create(v, f, frame=Frame.F_ANAT))
    sha = store.put(data, bucket="artifacts")
    with psycopg.connect(url) as c:
        c.execute(
            """INSERT INTO data.artifact (case_id, sha256, kind, frame, units, display_only,
                                          bucket, size_bytes)
               VALUES (%s, %s, 'scan_prepared', 'F_anat', 'mm', false, 'scans', %s)""",
            (case, sha, len(data)),
        )
    return sha


def request_lod(url: str, sha: str, case: str = CASE_A, budget: int = BUDGET) -> uuid.UUID:
    with role_conn(url) as c, c.transaction():
        return display.enqueue_display_lod(
            c, case_id=case, source_sha=sha, target_faces=budget, requested_by=USER
        ).job_id


def run_worker(url: str, store: Any) -> str | None:
    with role_conn(url, "worker_rw") as c:
        return Worker(
            c, "w1", make_handlers(DIGEST), InlineExecutor(), 60.0, store=store
        ).run_once()


def job_row(url: str, job_id: uuid.UUID) -> tuple[Any, ...]:
    with psycopg.connect(url) as c:
        row = c.execute(
            "SELECT status, error_code, result, attempts FROM ops.job WHERE id = %s", (job_id,)
        ).fetchone()
        assert row is not None
        return tuple(row)


def complete(url: str, case: str, result: dict[str, Any]) -> str:
    """What an owner's completion handler does with a succeeded LOD job (FN-JOB-04)."""
    with role_conn(url) as c, c.transaction():
        return display.record_display_lod(c, case, result)


def client(url: str, store: Any, cases: frozenset[str], budget: Callable[[], int]) -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with role_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=USER, role="technician", session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[deps.case_access] = lambda: lambda w, case_id: case_id in cases
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[display.budget_dependency] = budget
    return TestClient(app, raise_server_exceptions=False)


def lod_path(sha: str, case: str = CASE_A) -> str:
    return f"/api/v1/cases/{case}/artifacts/{sha}/display-lod"


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_lod_of_n_triangles_is_served(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store)  # 5 120 faces
    job_id = request_lod(url, sha)
    assert run_worker(url, store) == "succeeded"
    status, error, result, _ = job_row(url, job_id)
    assert (status, error) == ("succeeded", None)
    out = result["output_blobs"]["display_lod"]
    assert out["format"] == "jude-mesh/1" and store.exists(out["sha256"])
    lod_sha = complete(url, CASE_A, result)
    assert lod_sha == out["sha256"]
    assert complete(url, CASE_A, result) == lod_sha  # registering twice is a no-op

    api = client(url, store, frozenset({CASE_A}), lambda: BUDGET)
    r = api.get(lod_path(sha))
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["sha256"] == lod_sha and meta["source_sha256"] == sha
    assert 0 < meta["faces"] <= BUDGET and meta["source_faces"] == 5_120 and meta["decimated"]
    assert (meta["format"], meta["frame"], meta["target_faces"]) == ("jude-mesh/1", "F_anat",
                                                                     BUDGET)  # fmt: skip
    assert r.headers["cache-control"] == "no-store"
    blob = api.get(meta["href"])  # the bytes come through FN-BLB-02 (scope + read event)
    assert blob.status_code == 200 and len(blob.content) == meta["size_bytes"]
    pos, faces, scalar = decode_display_mesh(blob.content)
    assert faces.shape == (meta["faces"], 3) and pos.shape == (meta["vertices"], 3)
    assert scalar is None
    with psycopg.connect(url) as c:
        row = c.execute(
            "SELECT kind, display_only, parent_shas, bucket, units FROM data.artifact"
            " WHERE sha256 = %s",
            (lod_sha,),
        ).fetchall()
        reads = c.execute(
            "SELECT count(*) FROM audit.audit_event WHERE type = 'blob.read' AND object_id = %s",
            (lod_sha,),
        ).fetchone()
    assert row == [("display_lod", True, [sha], "artifacts", "mm")]
    assert reads is not None and reads[0] == 1


# --- budget, scope, INV-10 -----------------------------------------------------------------------


def test_budget_is_never_defaulted(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store)
    api = client(url, store, frozenset({CASE_A}), lambda: display.display_budget({}))
    r = api.get(lod_path(sha))
    assert (r.status_code, r.json()["error"]) == (409, "CONFIG_NOT_SET")
    for bad in ("", "0", "-3", "1e5", "many"):
        with pytest.raises(ApiError):
            display.display_budget({display.BUDGET_ENV: bad})
    assert display.display_budget({display.BUDGET_ENV: "250000"}) == 250_000


def test_no_lod_at_the_current_budget_is_404(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store, level=3)
    job_id = request_lod(url, sha)
    assert run_worker(url, store) == "succeeded"
    complete(url, CASE_A, job_row(url, job_id)[2])
    other_budget = client(url, store, frozenset({CASE_A}), lambda: BUDGET * 2)
    r = other_budget.get(lod_path(sha))
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    same = client(url, store, frozenset({CASE_A}), lambda: BUDGET)
    assert same.get(lod_path(sha)).status_code == 200


def test_case_scope(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store, case=CASE_B, level=2)
    job_id = request_lod(url, sha, case=CASE_B)
    assert run_worker(url, store) == "succeeded"
    complete(url, CASE_B, job_row(url, job_id)[2])
    only_a = client(url, store, frozenset({CASE_A}), lambda: BUDGET)
    for path in (lod_path(sha, CASE_B), lod_path(sha, CASE_A)):  # not visible / not in case A
        r = only_a.get(path)
        assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert client(url, store, frozenset({CASE_B}), lambda: BUDGET).get(
        lod_path(sha, CASE_B)).status_code == 200  # fmt: skip
    with pytest.raises(ValueError, match="source"):  # a LOD only registers in its source's case
        complete(url, CASE_A, job_row(url, job_id)[2])


def test_a_lod_is_never_a_lod_source(url: str, tmp_path: Path) -> None:  # INV-10
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store, level=3)
    job_id = request_lod(url, sha)
    assert run_worker(url, store) == "succeeded"
    lod_sha = complete(url, CASE_A, job_row(url, job_id)[2])
    with pytest.raises(ApiError) as err:
        request_lod(url, lod_sha)
    assert err.value.code == "NOT_FOUND"
    with pytest.raises(ApiError):
        request_lod(url, "a" * 64)  # not an artifact of the case at all
    r = client(url, store, frozenset({CASE_A}), lambda: BUDGET).get(lod_path(lod_sha))
    assert r.status_code == 404


# --- worker blob failures ------------------------------------------------------------------------


def test_missing_input_blob_fails_the_job_without_retry(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store, level=1)
    job_id = request_lod(url, sha)
    empty = FilesystemBlobStore(tmp_path / "elsewhere")  # the object is not there
    assert run_worker(url, empty) == "failed"
    assert job_row(url, job_id)[:2] == ("failed", "BLOB_MISSING")


class DownStore(FilesystemBlobStore):
    def get(self, sha: str) -> bytes:
        raise BlobStoreUnavailableError("down")


def test_store_outage_requeues_then_fails_storage_unavailable(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = source(url, store, level=1)
    job_id = request_lod(url, sha)
    assert run_worker(url, DownStore(tmp_path)) == "queued"
    assert job_row(url, job_id)[0] == "queued"
    for _ in range(2):
        run_worker(url, DownStore(tmp_path))
    status, error, _, attempts = job_row(url, job_id)
    assert (status, error, attempts) == ("failed", "STORAGE_UNAVAILABLE", 3)
