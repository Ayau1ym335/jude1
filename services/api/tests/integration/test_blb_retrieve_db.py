"""IT-FN-BLB-02: retrieve a blob with case scope, against Postgres (TSK-BLB-02-A).

Completion criterion: a blob of another case → 403. Also covered:
- the success path (bytes, ETag, a committed blob.read event);
- BLOB_MISSING for a missing or a corrupted object (integrity hold on every linked case, a
  blob.integrity_failed event, writes refused afterwards);
- an unknown SHA answers like an inaccessible one;
- prescription files are not served here;
- a storage outage is 503 and not an incident.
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
from jude_api.platform import blb, deps
from jude_api.platform.authz import ensure_case_writable
from jude_api.platform.blb import BlobStoreUnavailableError, FilesystemBlobStore
from jude_api.platform.blb_routes import BLOBS_PREFIX
from jude_api.platform.errors import ApiError

pytestmark = pytest.mark.integration

USER = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
CASE_A, CASE_B, CASE_C = "J-0000BB0A", "J-0000BB0B", "J-0000BB0C"
SCAN = b"solid synthetic test bytes, not a patient scan\n" * 10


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
        for case in (CASE_A, CASE_B, CASE_C):
            c.execute(
                """INSERT INTO clinical."case" (case_id, status, created_by)
                   VALUES (%s, 'active', %s) ON CONFLICT DO NOTHING""",
                (case, USER),
            )
    yield migrated_url
    with psycopg.connect(migrated_url) as c:
        c.execute("DELETE FROM data.artifact")
        c.execute('UPDATE clinical."case" SET integrity_hold_at = NULL, integrity_hold_sha = NULL')


def link(url: str, case: str, sha: str, kind: str = "scan_original", size: int = 1) -> None:
    bucket = {"prescription_file": "prescriptions", "export_stl": "exports"}.get(kind, "scans")
    with psycopg.connect(url) as c:
        c.execute(
            """INSERT INTO data.artifact (case_id, sha256, kind, display_only, bucket, size_bytes)
               VALUES (%s, %s, %s, false, %s, %s)""",
            (case, sha, kind, bucket, size),
        )


def client(url: str, store: Any, cases: frozenset[str]) -> TestClient:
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
    return TestClient(app, raise_server_exceptions=False)


SINCE = {"seq": 0}  # the audit log is append-only: each test reads only its own events


@pytest.fixture(autouse=True)
def _audit_mark(url: str) -> None:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT coalesce(max(seq), 0) FROM audit.audit_event").fetchone()
        SINCE["seq"] = int(row[0]) if row else 0


def events(url: str, kind: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return c.execute(
            "SELECT case_id, object_type, object_id, user_id FROM audit.audit_event"
            " WHERE type = %s AND seq > %s ORDER BY seq",
            (kind, SINCE["seq"]),
        ).fetchall()


def hold(url: str, case: str) -> tuple[Any, ...]:
    with psycopg.connect(url) as c:
        row = c.execute(
            'SELECT integrity_hold_at, integrity_hold_sha FROM clinical."case" WHERE case_id = %s',
            (case,),
        ).fetchone()
        assert row is not None
        return tuple(row)


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_blob_of_another_case_is_403(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = store.put(SCAN, bucket="scans")
    link(url, CASE_B, sha)
    r = client(url, store, frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{sha}")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    assert SCAN not in r.content and events(url, "blob.read") == []
    # an unknown SHA answers exactly the same: existence cannot be probed
    unknown = client(url, store, frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{'e' * 64}")
    assert unknown.status_code == 403
    assert {k: v for k, v in unknown.json().items() if k != "correlation_id"} == {
        k: v for k, v in r.json().items() if k != "correlation_id"
    }


# --- success path --------------------------------------------------------------------------------


def test_accessible_blob_is_served_with_etag_and_a_committed_read_event(
    url: str, tmp_path: Path
) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = store.put(SCAN, bucket="scans")
    link(url, CASE_A, sha)
    r = client(url, store, frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{sha}")
    assert r.status_code == 200 and r.content == SCAN
    assert r.headers["ETag"] == f'"{sha}"'
    assert r.headers["Content-Type"] == "application/octet-stream"
    assert "no-store" in r.headers["Cache-Control"]
    assert events(url, "blob.read") == [(CASE_A, "scan", sha, USER)]


def test_a_blob_in_two_cases_is_logged_against_the_accessible_one(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = store.put(SCAN, bucket="scans")
    link(url, CASE_A, sha)
    link(url, CASE_B, sha, kind="positive")
    r = client(url, store, frozenset({CASE_B})).get(f"{BLOBS_PREFIX}/{sha}")
    assert r.status_code == 200
    assert events(url, "blob.read") == [(CASE_B, "geometry", sha, USER)]
    both = client(url, store, frozenset({CASE_A, CASE_B})).get(f"{BLOBS_PREFIX}/{sha}")
    assert both.status_code == 200
    assert events(url, "blob.read")[-1][0] == CASE_A  # the smallest accessible case id


def test_prescription_files_are_not_served_here(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = store.put(b"synthetic prescription document", bucket="prescriptions")
    link(url, CASE_A, sha, kind="prescription_file")
    r = client(url, store, frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{sha}")
    assert r.status_code == 403  # read through FN-CAS-07, from its own bucket


def test_malformed_sha_is_rejected(url: str, tmp_path: Path) -> None:
    r = client(url, FilesystemBlobStore(tmp_path), frozenset({CASE_A})).get(
        f"{BLOBS_PREFIX}/{'A' * 64}"
    )
    assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID")


# --- BLOB_MISSING: integrity incident (one negative test per error code) ------------------------


def test_blob_missing_holds_every_linked_case(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = hashlib.sha256(b"never stored").hexdigest()
    link(url, CASE_A, sha)
    link(url, CASE_C, sha)
    r = client(url, store, frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{sha}")
    assert (r.status_code, r.json()["error"]) == (500, "BLOB_MISSING")
    assert hold(url, CASE_A)[1] == sha and hold(url, CASE_C)[1] == sha
    assert hold(url, CASE_A)[0] is not None and hold(url, CASE_B) == (None, None)
    assert events(url, "blob.integrity_failed") == [(CASE_A, "blob", sha, USER),
                                                    (CASE_C, "blob", sha, USER)]  # fmt: skip
    assert events(url, "blob.read") == []  # nothing was served
    with role_conn(url) as c:  # the case is read-only now
        with pytest.raises(ApiError) as refused:
            ensure_case_writable(c, CASE_A)
        assert refused.value.code == "CASE_INTEGRITY_HOLD"
        ensure_case_writable(c, CASE_B)  # an unrelated case stays writable


def test_corrupted_object_is_an_integrity_incident(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = store.put(SCAN, bucket="scans")
    path = store.path(sha)
    path.chmod(0o644)
    path.write_bytes(SCAN + b"x")  # the stored bytes no longer hash to their key
    link(url, CASE_A, sha)
    r = client(url, store, frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{sha}")
    assert (r.status_code, r.json()["error"]) == (500, "BLOB_MISSING")
    assert SCAN not in r.content and hold(url, CASE_A)[1] == sha


def test_a_second_incident_keeps_the_first_hold(url: str, tmp_path: Path) -> None:
    store = FilesystemBlobStore(tmp_path)
    sha = hashlib.sha256(b"missing one").hexdigest()
    link(url, CASE_A, sha)
    c = client(url, store, frozenset({CASE_A}))
    c.get(f"{BLOBS_PREFIX}/{sha}")
    first = hold(url, CASE_A)
    c.get(f"{BLOBS_PREFIX}/{sha}")
    assert hold(url, CASE_A) == first


def test_storage_outage_is_503_and_not_an_incident(url: str) -> None:
    class Down:
        def get(self, sha: str) -> bytes:
            raise BlobStoreUnavailableError("down")

    sha = hashlib.sha256(b"x").hexdigest()
    link(url, CASE_A, sha)
    r = client(url, Down(), frozenset({CASE_A})).get(f"{BLOBS_PREFIX}/{sha}")
    assert (r.status_code, r.json()["error"]) == (503, "STORAGE_UNAVAILABLE")
    assert hold(url, CASE_A) == (None, None) and events(url, "blob.integrity_failed") == []


def test_hold_columns_are_set_together(url: str) -> None:
    with psycopg.connect(url) as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute(
            'UPDATE clinical."case" SET integrity_hold_at = now() WHERE case_id = %s', (CASE_A,)
        )
