"""IT-FN-SCN-02: upload -> parse job in the worker -> completion in the API, on Postgres
(TSK-SCN-02-J; FR-010, FR-015, INT-01..03, SEC-07).

The whole path as deployed: the API stores the upload and queues ``scan.parse.v1``; one worker
iteration parses it; the API's completion handler records the outcome on the scan with one
``scan.parsed`` event. Synthetic fixtures only (T4 format set).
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

from jude_api.domain.scn.parse import completion_handlers
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_kernel.core import decode_mesh
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000eb")
CASE = "J-0000005D"
DIGEST = "sha256:" + "b" * 64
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


def upload(url: str, store: Any, data: bytes, name: str) -> dict[str, Any]:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with role_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH, role="technician", session_id="0" * 64, ui_session_id=None)  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    headers = {"Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/octet-stream"}
    r = TestClient(app).post(f"/api/v1/cases/{CASE}/scans", params={"file_name": name},
                             content=data, headers=headers)  # fmt: skip
    assert r.status_code == 202, r.text
    return dict(r.json())


def work(url: str, store: Any) -> tuple[str, str]:
    """One worker iteration (production handlers only), then the API's completion handler."""
    with role_conn(url, "worker_rw") as c:
        outcome = Worker(c, "w1", make_handlers(DIGEST), InlineExecutor(), 60.0,
                         store=store).run_once()  # fmt: skip
    with role_conn(url) as c:
        done = completion.complete_one(c, completion_handlers(), lambda: datetime.now(UTC))
    assert done is not None
    return str(outcome), done[1]


def scan(url: str, scan_id: str) -> tuple[Any, ...]:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT status, import_sha, file_format, import_report, reject_reason"
                        " FROM geometry.scan WHERE id = %s", (scan_id,)).fetchone()  # fmt: skip
    assert row is not None
    return tuple(row)


def parsed_event(url: str) -> dict[str, Any]:
    with psycopg.connect(url) as c:
        row = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.parsed' ORDER BY e.seq DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    return dict(row[0])


@pytest.mark.parametrize("name", ["sphere_le.ply", "sphere.obj", "sphere_ascii.stl"])
def test_an_upload_is_parsed_and_recorded(url: str, tmp_path: Path, name: str) -> None:
    store = FilesystemBlobStore(tmp_path)
    up = upload(url, store, (T4 / name).read_bytes(), name.upper())
    assert work(url, store) == ("succeeded", "applied")
    status, import_sha, fmt, report, reason = scan(url, up["scan_id"])
    assert (status, reason) == ("parsed", None) and fmt == report["format"]
    assert (report["n_vertices"], report["n_faces"]) == (162, 320)
    mesh = decode_mesh(store.get(import_sha))
    reference = decode_mesh((T4 / "expected_sphere.jarr").read_bytes())
    assert mesh.V[mesh.F].tobytes() == reference.V[reference.F].tobytes()
    with psycopg.connect(url) as c:
        art = c.execute("SELECT kind, frame, units, parent_shas, bucket FROM data.artifact"
                        " WHERE sha256 = %s", (import_sha,)).fetchone()  # fmt: skip
    assert art is not None and art[:3] == ("scan_original", "F_file", "file")
    assert [p.strip() for p in art[3]] == [up["original_sha"]] and art[4] == "artifacts"
    event = parsed_event(url)
    assert event["outcome"] == "parsed" and event["import_sha"] == import_sha


@pytest.mark.parametrize(
    ("data", "reason"),
    [(bytes(range(256)) * 9, "FILE_UNREADABLE"), (None, "FACE_LIMIT")],
)
def test_a_refused_file_rejects_the_scan_without_derived_objects(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: bytes | None, reason: str
) -> None:
    if data is None:  # a valid sphere over a face cap of 100
        monkeypatch.setenv("JUDE_MAX_FACES", "100")
        data = (T4 / "sphere_binary.stl").read_bytes()
    store = FilesystemBlobStore(tmp_path)
    up = upload(url, store, data, "scan.stl")
    assert work(url, store) == ("failed", "applied")
    status, import_sha, _fmt, _report, why = scan(url, up["scan_id"])
    assert (status, import_sha, why) == ("rejected", None, reason)
    with psycopg.connect(url) as c:
        kinds = [r[0] for r in c.execute("SELECT bucket FROM data.artifact").fetchall()]
    assert kinds == ["scans"]  # only the uploaded file itself
    assert parsed_event(url) == {"outcome": "rejected", "reason": reason}


def test_a_finished_scan_is_not_parsed_twice(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    up = upload(url, store, (T4 / "sphere.obj").read_bytes(), "a.obj")
    assert work(url, store) == ("succeeded", "applied")
    with psycopg.connect(url) as c:  # the same job's result arriving again is superseded
        c.execute("UPDATE ops.job SET completion = NULL, completed_at = NULL")
    with role_conn(url) as c:
        again = completion.complete_one(c, completion_handlers(), lambda: datetime.now(UTC))
    assert again is not None and again[1] == "superseded_result"
    assert scan(url, up["scan_id"])[0] == "parsed"
