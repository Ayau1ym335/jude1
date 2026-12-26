"""IT-FN-UIX-05: region selection resolved on the server, end to end on Postgres (TSK-UIX-05-B;
FR-020, FR-050, FR-179; TC-FR-020, TC-FR-050, TC-FR-179).

API queues ``uix.select.v1`` for a full-resolution case mesh -> one worker iteration resolves it
-> the job's report (``GET /api/v1/jobs/{id}``) carries the face ids. Completion criterion: the
server-resolved face set equals the brute-force projection (the kernel's selection is checked
against an exact brute force in packages/kernel/tests/test_k04_selection.py; here the served
set equals a direct call on the same full-resolution mesh). Selecting changes nothing: no
audit event, no artifact. Synthetic geometry only.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import numpy as np
import psycopg
import pytest

from jude_api.main import create_app
from jude_api.platform import blb, deps
from jude_fixtures.geometry import icosphere
from jude_kernel.core import Frame, MeshArrays, encode_mesh
from jude_kernel.k04_anchors.selection import component_faces, select_in_polygon
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000c5")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000c6")
CASE = "J-0000CC0D"
DIGEST = "sha256:" + "ce" * 32
LASSO = [[-0.4, -0.3], [0.35, -0.45], [0.5, 0.2], [0.0, 0.05], [-0.3, 0.5]]  # concave


def camera() -> list[float]:
    """Looking down -z from z = 200 mm, orthographic, 100 mm half-width (row-major)."""
    s = 1.0 / 100.0
    return [s, 0, 0, 0, 0, s, 0, 0, 0, 0, -s, 0, 0, 0, 0, 1.0]


@contextmanager
def role_conn(url: str, role: str = "app_rw") -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute(f"SET ROLE {role}")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, TECH))  # fmt: skip
    return empty_db_url


@pytest.fixture
def store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path)


def the_mesh() -> MeshArrays:
    v, f = icosphere(3, 75.0)
    return MeshArrays.create(v, f, frame=Frame.F_SCAN)


def artifact(url: str, store: Any, kind: str = "scan_mm", *, display_only: bool = False) -> str:
    data = encode_mesh(the_mesh())
    sha = store.put(data if not display_only else data + b" ", bucket="artifacts")
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO data.artifact (case_id, sha256, kind, frame, units, display_only,
                                                bucket, size_bytes)
                     VALUES (%s, %s, %s, 'F_scan', 'mm', %s, 'artifacts', %s)""",
                  (CASE, sha, kind, display_only, len(data)))  # fmt: skip
    return str(sha)


def client(url: str, store: Any, role: str = "technician", *, scope: bool = True) -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with role_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    if not scope:
        app.dependency_overrides[deps.case_access] = lambda: lambda who, case_id: False
    return TestClient(app, raise_server_exceptions=False)


def select(url: str, store: Any, sha: str, body: Any, role: str = "technician", **kw: Any) -> Any:
    path = f"/api/v1/cases/{CASE}/artifacts/{sha}/selection"
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    return client(url, store, role, **kw).post(path, json=body, headers=headers)


def resolve(url: str, store: Any, job_id: str) -> dict[str, Any]:
    with role_conn(url, "worker_rw") as c:
        assert Worker(c, "w1", make_handlers(DIGEST), InlineExecutor(), 60.0,
                      store=store).run_once() == "succeeded"  # fmt: skip
    r = client(url, store).get(f"/api/v1/jobs/{job_id}")
    assert r.status_code == 200, r.text
    return dict(r.json()["result"]["report"])


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_the_served_face_set_is_the_full_resolution_projection(
    url: str, store: Any
) -> None:
    sha = artifact(url, store)
    r = select(url, store, sha, {"mode": "polygon", "polygon": LASSO, "view_projection": camera()})
    assert r.status_code == 202, r.text
    assert r.json()["href"] == f"/api/v1/jobs/{r.json()['job_id']}"
    report = resolve(url, store, r.json()["job_id"])
    m = the_mesh()
    vp = np.array(camera()).reshape(4, 4)
    expected = select_in_polygon(m.V, m.F, vp, LASSO).tolist()
    assert report["face_ids"] == expected and report["selected"] == len(expected) > 0
    assert report["mesh_faces"] == m.n_faces and report["mesh_sha256"] == sha


def test_component_pick(url: str, store: Any) -> None:
    sha = artifact(url, store, "positive")
    r = select(url, store, sha, {"mode": "component", "face_id": 7})
    report = resolve(url, store, r.json()["job_id"])
    m = the_mesh()
    assert report["face_ids"] == component_faces(m.V, m.F, 7).tolist() == list(range(m.n_faces))


def test_selecting_changes_nothing(url: str, store: Any) -> None:
    sha = artifact(url, store)
    resolve(url, store, select(url, store, sha, {"mode": "component", "face_id": 0}).json()[
        "job_id"])  # fmt: skip
    with psycopg.connect(url) as c:
        assert c.execute("SELECT count(*) FROM audit.audit_event").fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM data.artifact").fetchone() == (1,)


# --- refusals ------------------------------------------------------------------------------------


def test_only_full_resolution_meshes_of_the_case(url: str, store: Any) -> None:
    lod = artifact(url, store, "display_lod", display_only=True)
    body = {"mode": "component", "face_id": 0}
    for sha in (lod, "0" * 64):
        r = select(url, store, sha, body)
        assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    sha = artifact(url, store)
    r = select(url, store, sha, body, scope=False)
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    r = select(url, store, sha, body, role="clinic_admin")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    with psycopg.connect(url) as c:
        assert c.execute("SELECT count(*) FROM ops.job").fetchone() == (0,)


@pytest.mark.parametrize(
    "body",
    [{"mode": "polygon", "polygon": LASSO}, {"mode": "polygon", "view_projection": camera()},
     {"mode": "polygon", "polygon": LASSO[:2], "view_projection": camera()},
     {"mode": "polygon", "polygon": [[1.5, 0], [0, 0], [0, 1]], "view_projection": camera()},
     {"mode": "polygon", "polygon": LASSO, "view_projection": camera()[:15]},
     {"mode": "polygon", "polygon": LASSO, "view_projection": camera(), "face_id": 1},
     {"mode": "component"}, {"mode": "component", "face_id": -1},
     {"mode": "component", "face_id": 1, "polygon": LASSO}, {"mode": "brush", "face_id": 1}],
)  # fmt: skip
def test_malformed_requests(url: str, store: Any, body: dict[str, Any]) -> None:
    r = select(url, store, artifact(url, store), body)
    assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID"), body
