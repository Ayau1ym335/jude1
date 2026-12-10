"""IT-FN-CAS-07: view or download a prescription document on Postgres (TSK-CAS-07-B; FR-164,
SEC-15, SEC-16; TC-FR-164, TC-SEC-15, TC-SEC-16).

Completion criteria: each view or download creates one read event (``prescription.read``); the
file name carries the pseudonymous case ID only. Synthetic documents only.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.cas.prescriptions import download_name
from jude_api.main import create_app
from jude_api.platform import blb, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000fd")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000fe")
CASE = "J-00000065"
PDF = b"%PDF-1.4\n% synthetic prescription, no patient data\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic" * 20


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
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
                     VALUES (%s, 'active', %s)""", (CASE, ADMIN))  # fmt: skip
        c.execute("""INSERT INTO clinical.consent_ref (case_id, version, reference,
                         document_date, scopes, created_by)
                     VALUES (%s, 1, 'SOGL-1', '2026-11-30', '{care}', %s)""",
                  (CASE, ADMIN))  # fmt: skip
    return empty_db_url


@pytest.fixture
def store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path)


def client(url: str, store: Any, role: str = "technician", *, scope: bool = True) -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    if not scope:
        app.dependency_overrides[deps.case_access] = lambda: lambda who, case_id: False
    return TestClient(app, raise_server_exceptions=False)


def attach(url: str, store: Any, body: bytes, name: str) -> dict[str, Any]:
    r = client(url, store).post(f"/api/v1/cases/{CASE}/prescriptions",
                                params={"file_name": name}, content=body,
                                headers={"Idempotency-Key": str(uuid.uuid4()),
                                         "Content-Type": "application/octet-stream"})  # fmt: skip
    assert r.status_code == 201, r.text
    return dict(r.json())


def file(url: str, store: Any, pid: str, role: str = "technician", **params: str) -> Any:
    return client(url, store, role).get(f"/api/v1/prescriptions/{pid}/file", params=params)


def reads(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT user_id, case_id, object_type, object_id FROM audit.audit_event"
            " WHERE type = 'prescription.read' ORDER BY seq").fetchall()]  # fmt: skip


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_each_view_or_download_creates_one_read_event(
    url: str, store: Any
) -> None:
    p = attach(url, store, PDF, "Иванов рецепт.pdf")
    assert file(url, store, p["id"]).status_code == 200
    assert file(url, store, p["id"], "clinic_admin", disposition="inline").status_code == 200
    assert reads(url) == [(TECH, CASE, "prescription", p["id"]),
                          (ADMIN, CASE, "prescription", p["id"])]  # fmt: skip


def test_completion_criterion_the_file_name_carries_the_case_id_only(url: str, store: Any) -> None:
    first = attach(url, store, PDF, "Иванов рецепт.pdf")
    second = attach(url, store, PNG, "Petrov.png")
    r = file(url, store, second["id"])
    assert r.headers["content-disposition"] == f'attachment; filename="{CASE}_prescription_2.png"'
    r = file(url, store, first["id"], disposition="inline")
    assert r.headers["content-disposition"] == f'inline; filename="{CASE}_prescription_1.pdf"'
    assert "Иванов" not in str(r.headers) and "Petrov" not in str(reads(url))


# --- the bytes, refusals, integrity --------------------------------------------------------------


def test_the_file_is_served_byte_for_byte(url: str, store: Any) -> None:
    p = attach(url, store, PNG, "x.png")
    r = file(url, store, p["id"])
    assert r.content == PNG and r.headers["content-type"] == "image/png"
    assert r.headers["etag"] == f'"{p["sha256"]}"' and r.headers["cache-control"] == "no-store"


def test_refusals(url: str, store: Any) -> None:
    p = attach(url, store, PDF, "x.pdf")
    r = client(url, store, scope=False).get(f"/api/v1/prescriptions/{p['id']}/file")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    r = file(url, store, str(uuid.uuid4()))
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert file(url, store, "not-a-uuid").status_code == 422
    assert file(url, store, p["id"], disposition="open").status_code == 422
    assert reads(url) == []


def test_a_missing_file_is_an_integrity_incident(url: str, store: Any, tmp_path: Path) -> None:
    p = attach(url, store, PDF, "x.pdf")
    for path in tmp_path.rglob(p["sha256"]):
        path.chmod(0o666)
        path.unlink()
    r = file(url, store, p["id"])
    assert (r.status_code, r.json()["error"]) == (500, "BLOB_MISSING")
    with psycopg.connect(url) as c:
        hold = c.execute('SELECT integrity_hold_sha FROM clinical."case" WHERE case_id = %s',
                         (CASE,)).fetchone()  # fmt: skip
    assert hold is not None and hold[0].strip() == p["sha256"]
    assert reads(url) == []


def test_download_names() -> None:
    assert download_name("J-0000000A", 3, "image/jpeg") == "J-0000000A_prescription_3.jpg"
    assert download_name("J-0000000A", 1, "application/pdf") == "J-0000000A_prescription_1.pdf"
