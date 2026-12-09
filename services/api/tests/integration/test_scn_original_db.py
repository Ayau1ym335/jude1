"""IT-FN-SCN-12: download the original scan on Postgres (TSK-SCN-12-B; FR-011, SEC-15, SEC-16;
TC-FR-011, TC-SEC-15, TC-SEC-16).

Completion criteria: the download is byte-identical, and its hash is shown in the case view.
The read is logged (blob.read) before the bytes leave; the file name is pseudonymous.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.main import create_app
from jude_api.platform import blb, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000ec")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000ed")
CASE = "J-0000005E"
T4 = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T4" / "format_set"


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    with psycopg.connect(empty_db_url) as c:
        c.execute('INSERT INTO clinical."case" (case_id, status, created_by) VALUES (%s, %s, %s)',
                  (CASE, "active", ADMIN))  # fmt: skip
        c.execute(
            "INSERT INTO clinical.consent_ref (case_id, version, reference, document_date, scopes,"
            " created_by) VALUES (%s, 1, 'SOGL-1', '2026-11-30', '{care}', %s)",
            (CASE, ADMIN),
        )
    monkeypatch.setenv("JUDE_UPLOAD_MAX_BYTES", str(1 << 22))
    monkeypatch.setenv("JUDE_MAX_FACES", "1000000")
    return empty_db_url


def client(url: str, store: Any, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None,
    )  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    return TestClient(app, raise_server_exceptions=False)


def upload(api: TestClient, data: bytes, name: str) -> dict[str, Any]:
    headers = {"Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/octet-stream"}
    r = api.post(f"/api/v1/cases/{CASE}/scans", params={"file_name": name}, content=data,
                 headers=headers)  # fmt: skip
    assert r.status_code == 202, r.text
    return dict(r.json())


def test_completion_criterion_byte_identical_and_hash_in_case_view(
    url: str, tmp_path: Path
) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    first = (T4 / "sphere_binary.stl").read_bytes()
    second = (T4 / "sphere.obj").read_bytes()
    a = upload(api, first, "Иванов голова.STL")
    b = upload(api, second, "visit2.obj")
    r = api.get(f"/api/v1/scans/{a['scan_id']}/original")
    assert r.status_code == 200 and r.content == first  # byte for byte
    assert r.headers["etag"] == f'"{hashlib.sha256(first).hexdigest()}"'
    assert r.headers["content-disposition"] == f'attachment; filename="{CASE}_scan_1.stl"'
    rb = api.get(f"/api/v1/scans/{b['scan_id']}/original")
    assert rb.content == second
    assert rb.headers["content-disposition"] == f'attachment; filename="{CASE}_scan_2.obj"'
    contents = api.get(f"/api/v1/cases/{CASE}/contents").json()["objects"]
    scans = {o["id"]: o["sha256"] for o in contents if o["type"] == "scan"}
    assert scans == {a["scan_id"]: a["original_sha"], b["scan_id"]: b["original_sha"]}
    assert all(o["sha256"] is None for o in contents if o["type"] != "scan")


def test_the_read_is_logged(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    up = upload(api, (T4 / "sphere_le.ply").read_bytes(), "a.ply")
    assert api.get(f"/api/v1/scans/{up['scan_id']}/original").status_code == 200
    with psycopg.connect(url) as c:
        rows = c.execute("SELECT user_id, case_id, object_id FROM audit.audit_event"
                         " WHERE type = 'blob.read'").fetchall()  # fmt: skip
    assert [tuple(r) for r in rows] == [(TECH, CASE, up["original_sha"])]


def test_a_missing_original_is_an_integrity_incident(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    up = upload(api, (T4 / "sphere.obj").read_bytes(), "a.obj")
    for path in tmp_path.rglob(up["original_sha"]):
        path.chmod(0o666)
        path.unlink()
    r = api.get(f"/api/v1/scans/{up['scan_id']}/original")
    assert (r.status_code, r.json()["error"]) == (500, "BLOB_MISSING")
    with psycopg.connect(url) as c:
        hold = c.execute('SELECT integrity_hold_sha FROM clinical."case" WHERE case_id = %s',
                         (CASE,)).fetchone()  # fmt: skip
    assert hold is not None and hold[0].strip() == up["original_sha"]


def test_refusals(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    up = upload(client(url, store), (T4 / "sphere.obj").read_bytes(), "a.obj")
    r = client(url, store, "clinic_admin").get(f"/api/v1/scans/{up['scan_id']}/original")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    r = client(url, store).get(f"/api/v1/scans/{uuid.uuid4()}/original")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert client(url, store).get("/api/v1/scans/not-a-uuid/original").status_code == 422
