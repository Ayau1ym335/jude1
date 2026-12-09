"""IT-FN-SCN-01: upload a scan file on Postgres (TSK-SCN-01-B; FR-010, FR-011, FR-015, SEC-07,
SEC-12, SEC-17, NFR-03).

Completion criteria: the downloaded original is byte-identical; refusals leave the case
unchanged (no scan, artifact, job, event or blob). The gates come in FS order: CASE_ARCHIVED,
CONSENT_REF_MISSING, REAL_DATA_DISABLED. Synthetic fixtures only (T2 phantom).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.main import create_app
from jude_api.platform import blb, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000e9")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000ea")
CASE = "J-0000005C"
SCANS = f"/api/v1/cases/{CASE}/scans"
PHANTOM = (Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T2" / "cap_planar_z-20"
           / "mesh.stl").read_bytes()  # fmt: skip
CAP = len(PHANTOM) + 100
BIG = PHANTOM + bytes(200)  # over the cap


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
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, ADMIN))  # fmt: skip
    monkeypatch.setenv("JUDE_UPLOAD_MAX_BYTES", str(CAP))
    monkeypatch.setenv("JUDE_MAX_FACES", "1000000")
    return empty_db_url


def consent(url: str, scopes: str = "{care}") -> None:
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO clinical.consent_ref (case_id, version, reference, document_date,
                         scopes, created_by)
                     SELECT %s, coalesce(max(version), 0) + 1, 'SOGL-1', '2026-11-30', %s, %s
                       FROM clinical.consent_ref WHERE case_id = %s""",
                  (CASE, scopes, ADMIN, CASE))  # fmt: skip


def real_data(url: str, enabled: bool) -> None:
    sections = {"real_patient_data_enabled": enabled,
                "privacy_records": {"decision_record_id": "DR-2026-11-12",
                                    "ver22_record_id": "VER22-1"}}  # fmt: skip
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (1, %s, false, 'active', true, %s)""",
                  (Jsonb({"schema": "config/1", "sections": sections}), TECH))  # fmt: skip


def client(url: str, store: Any, *, role: str = "technician", env: str = "test") -> TestClient:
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
    app.dependency_overrides[config_safety.environment] = lambda: env
    return TestClient(app, raise_server_exceptions=False)


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/octet-stream"}


def post(api: TestClient, body: Any = PHANTOM, name: str = "phantom.stl",
         headers: dict[str, str] | None = None) -> Any:  # fmt: skip
    return api.post(SCANS, params={"file_name": name}, content=body, headers=headers or key())


def state(url: str, store_dir: Path) -> tuple[int, int, int, int, int]:
    with psycopg.connect(url) as c:
        counts = [c.execute(q).fetchone()[0] for q in (  # type: ignore[index]
            "SELECT count(*) FROM geometry.scan", "SELECT count(*) FROM data.artifact",
            "SELECT count(*) FROM ops.job",
            "SELECT count(*) FROM audit.audit_event WHERE type = 'scan.uploaded'")]  # fmt: skip
    blobs = sum(1 for p in store_dir.rglob("*") if p.is_file())
    return (*counts, blobs)


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_downloaded_original_is_byte_identical(
    url: str, tmp_path: Path
) -> None:
    consent(url)
    store = FilesystemBlobStore(tmp_path)
    api = client(url, store)
    r = post(api, name="Фантом T2.STL")  # any script, any case of extension
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["original_sha"] == hashlib.sha256(PHANTOM).hexdigest()
    assert body["size_bytes"] == len(PHANTOM)
    download = api.get(f"/api/v1/blobs/{body['original_sha']}")
    assert download.status_code == 200 and download.content == PHANTOM
    with psycopg.connect(url) as c:
        scan = c.execute("SELECT status, original_sha, file_name, size_bytes, uploaded_by"
                         " FROM geometry.scan WHERE id = %s",
                         (body["scan_id"],)).fetchone()  # fmt: skip
        job = c.execute("SELECT type, status, case_id, payload FROM ops.job WHERE id = %s",
                        (body["job_id"],)).fetchone()  # fmt: skip
        art = c.execute("SELECT kind, bucket, size_bytes FROM data.artifact"
                        " WHERE case_id = %s", (CASE,)).fetchall()  # fmt: skip
        event = c.execute(
            "SELECT e.object_id, e.user_id, s.summary_after FROM audit.audit_event e"
            " JOIN audit.audit_summary s ON s.seq = e.seq WHERE e.type = 'scan.uploaded'"
        ).fetchone()
    assert scan == ("uploaded", body["original_sha"], "Фантом T2.STL", len(PHANTOM), TECH)
    assert job is not None and job[:3] == ("scan.parse.v1", "queued", CASE)
    assert job[3]["inputs"] == [body["original_sha"]]
    assert job[3]["params"] == {"scan_id": body["scan_id"], "max_faces": 1_000_000}
    assert art == [("scan_original", "scans", len(PHANTOM))]
    assert event is not None and event[:2] == (body["scan_id"], TECH)
    assert "Фантом" not in str(event[2])  # the file name stays out of the audit log


@pytest.mark.parametrize(
    ("setup", "code", "status"),
    [
        ("archived", "CASE_ARCHIVED", 409),
        ("no_consent", "CONSENT_REF_MISSING", 409),
        ("consent_without_care", "CONSENT_REF_MISSING", 409),
        ("real_data_off", "REAL_DATA_DISABLED", 409),
        ("real_data_unset", "CONFIG_NOT_SET", 409),
        ("no_cap", "CONFIG_NOT_SET", 409),
        ("no_face_cap", "CONFIG_NOT_SET", 409),
        ("too_large", "FILE_TOO_LARGE", 413),
        ("too_large_streamed", "FILE_TOO_LARGE", 413),
        ("empty", "FILE_EMPTY", 422),
    ],
)
def test_completion_criterion_refusals_leave_the_case_unchanged(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setup: str, code: str, status: int
) -> None:
    env = "test"
    body: Any = PHANTOM
    consent(url, "{internal_qa}" if setup == "consent_without_care" else "{care}")
    if setup in ("no_consent", "consent_without_care"):
        with psycopg.connect(url) as c:
            if setup == "no_consent":
                c.execute("DELETE FROM clinical.consent_ref")
    if setup == "archived":
        with psycopg.connect(url) as c:
            c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                             archived_at = now()""", (ADMIN,))  # fmt: skip
    if setup.startswith("real_data"):
        env = "production"
        if setup == "real_data_off":
            real_data(url, enabled=False)
    if setup == "no_cap":
        monkeypatch.delenv("JUDE_UPLOAD_MAX_BYTES")
    if setup == "no_face_cap":
        monkeypatch.delenv("JUDE_MAX_FACES")
    if setup == "too_large":
        body = PHANTOM + b"\x00" * 200
    if setup == "too_large_streamed":  # no Content-Length: refused while streaming
        body = iter([PHANTOM, b"\x00" * 200])
    if setup == "empty":
        body = b""
    store = FilesystemBlobStore(tmp_path)
    before = state(url, tmp_path)
    r = post(client(url, store, env=env), body)
    assert (r.status_code, r.json()["error"]) == (status, code), r.text
    assert state(url, tmp_path) == before == (0, 0, 0, 0, 0)


# --- gates, names, replay, roles -----------------------------------------------------------------


def test_gates_come_in_fs_order(url: str, tmp_path: Path) -> None:
    """Each gate answers before the size cap: an oversized body never gets 413 first."""
    store = FilesystemBlobStore(tmp_path)
    real_data(url, enabled=False)  # everything wrong at once
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now()""", (ADMIN,))  # fmt: skip
    first = post(client(url, store, env="production"), BIG)
    assert first.json()["error"] == "CASE_ARCHIVED"
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'active', archived_by = NULL,
                         archived_at = NULL""")  # fmt: skip
    second = post(client(url, store, env="production"), BIG)
    assert second.json()["error"] == "CONSENT_REF_MISSING"
    consent(url)
    third = post(client(url, store, env="production"), BIG)
    assert third.json()["error"] == "REAL_DATA_DISABLED"


def test_enabled_real_data_lets_production_uploads_in(url: str, tmp_path: Path) -> None:
    consent(url)
    real_data(url, enabled=True)
    r = post(client(url, FilesystemBlobStore(tmp_path), env="production"))
    assert r.status_code == 202, r.text


@pytest.mark.parametrize("name", ["a/b.stl", "..\\x.stl", "tab\there.stl", ""])
def test_unsafe_file_names_are_refused(url: str, tmp_path: Path, name: str) -> None:
    consent(url)
    r = post(client(url, FilesystemBlobStore(tmp_path)), name=name)
    assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID")


def test_a_replay_records_one_scan_and_another_file_is_refused(url: str, tmp_path: Path) -> None:
    consent(url)
    api, headers = client(url, FilesystemBlobStore(tmp_path)), key()
    a, b = post(api, headers=headers), post(api, headers=headers)
    assert a.status_code == b.status_code == 202 and a.content == b.content
    assert b.headers.get("Idempotent-Replayed") == "true"
    other = post(api, PHANTOM[:-1], headers=headers)
    assert (other.status_code, other.json()["error"]) == (422, "IDEMPOTENCY_KEY_REUSED")
    assert state(url, tmp_path)[0] == 1


def test_the_clinic_admin_cannot_upload(url: str, tmp_path: Path) -> None:
    consent(url)
    r = post(client(url, FilesystemBlobStore(tmp_path), role="clinic_admin"))
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")


def test_unknown_case_is_not_found(url: str, tmp_path: Path) -> None:
    api = client(url, FilesystemBlobStore(tmp_path))
    r = api.post("/api/v1/cases/J-0000ZZZZ/scans", params={"file_name": "x.stl"},
                 content=PHANTOM, headers=key())  # fmt: skip
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
