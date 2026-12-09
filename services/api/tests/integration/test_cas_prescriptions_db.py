"""IT-FN-CAS-06: attach a prescription document on Postgres (TSK-CAS-06-B; FR-164, DATA-10,
SEC-18, SEC-13; IDR-29; TC-DATA-10, TC-FR-164, TC-SEC-13, TC-SEC-18).

Completion criteria: the stored file is byte-identical to the upload (what FN-CAS-07 serves);
approval without any attached file is refused with PRESCRIPTION_MISSING (the gate approval
calls). Synthetic documents only.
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

from jude_api.domain.cas import prescriptions
from jude_api.domain.cas.prescriptions import ensure_prescription_attached
from jude_api.main import create_app
from jude_api.platform import blb, config_safety, deps
from jude_api.platform.errors import ApiError
from jude_platform.blobs import FilesystemBlobStore

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000fb")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000fc")
CASE = "J-00000064"
URL = f"/api/v1/cases/{CASE}/prescriptions"
PDF = b"%PDF-1.4\n% synthetic prescription, no patient data\n%%EOF\n"
JPEG = b"\xff\xd8\xff\xe0" + b"synthetic" * 20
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
    consent(empty_db_url)
    return empty_db_url


@pytest.fixture
def store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path)


def consent(url: str, scopes: str = "{care}") -> None:
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO clinical.consent_ref (case_id, version, reference, document_date,
                         scopes, created_by)
                     SELECT %s, coalesce(max(version), 0) + 1, 'SOGL-1', '2026-11-30', %s, %s
                       FROM clinical.consent_ref WHERE case_id = %s""",
                  (CASE, scopes, ADMIN, CASE))  # fmt: skip


def client(url: str, store: Any, *, role: str = "technician", env: str = "test") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: env
    return TestClient(app, raise_server_exceptions=False)


def attach(url: str, store: Any, body: bytes = PDF, *, name: str = "rx.pdf",
           label: str | None = None, role: str = "technician",
           env: str = "test") -> Any:  # fmt: skip
    params = {"file_name": name, **({"label": label} if label is not None else {})}
    headers = {"Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/octet-stream"}
    return client(url, store, role=role, env=env).post(URL, params=params, content=body,
                                                        headers=headers)  # fmt: skip


def gate(url: str) -> str | None:
    with app_conn(url) as c:
        try:
            ensure_prescription_attached(c, CASE)
        except ApiError as e:
            return e.code
    return None


def counts(url: str) -> tuple[int, int, int]:
    with psycopg.connect(url) as c:
        row = c.execute(
            "SELECT (SELECT count(*) FROM clinical.prescription),"
            " (SELECT count(*) FROM data.artifact WHERE kind = 'prescription_file'),"
            " (SELECT count(*) FROM audit.audit_event WHERE type = 'case.prescription_attached')"
        ).fetchone()
    assert row is not None
    return int(row[0]), int(row[1]), int(row[2])


# --- completion criteria -------------------------------------------------------------------------


@pytest.mark.parametrize(("body", "mime"), [(PDF, "application/pdf"), (JPEG, "image/jpeg"),
                                            (PNG, "image/png")])  # fmt: skip
def test_completion_criterion_the_stored_file_is_byte_identical(
    url: str, store: Any, body: bytes, mime: str
) -> None:
    r = attach(url, store, body, name="Рецепт.pdf", label="Назначение 1")
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["sha256"], p["mime"], p["size_bytes"]) == (hashlib.sha256(body).hexdigest(), mime,
                                                         len(body))  # fmt: skip
    assert (p["file_name"], p["label"], p["attached_by"]) == ("Рецепт.pdf", "Назначение 1",
                                                              str(TECH))  # fmt: skip
    assert store.get(p["sha256"]) == body  # stored unmodified (DATA-10)
    with psycopg.connect(url) as c:
        art = c.execute("SELECT kind, bucket, size_bytes FROM data.artifact WHERE sha256 = %s",
                        (p["sha256"],)).fetchone()  # fmt: skip
    assert art == ("prescription_file", "prescriptions", len(body))


def test_completion_criterion_approval_without_a_prescription_is_refused(
    url: str, store: Any
) -> None:
    assert gate(url) == "PRESCRIPTION_MISSING"
    attach(url, store)
    assert gate(url) is None


# --- type, size, gates ---------------------------------------------------------------------------


def test_the_type_comes_from_the_signature_never_the_name(url: str, store: Any) -> None:
    assert attach(url, store, PNG, name="scan.pdf").json()["mime"] == "image/png"
    for body in (b"GIF89a synthetic", b"PK\x03\x04 docx", b"%PD", b"\xff\xd8"):
        r = attach(url, store, body, name="rx.pdf")
        assert (r.status_code, r.json()["error"]) == (415, "UNSUPPORTED_TYPE"), body
    assert counts(url) == (1, 1, 1)


def test_the_size_limit(url: str, store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert prescriptions.MAX_BYTES == 20 * 1024 * 1024  # IDR-29
    monkeypatch.setattr(prescriptions, "MAX_BYTES", len(PDF))
    assert attach(url, store, PDF).status_code == 201  # exactly the limit
    r = attach(url, store, PDF + b" ")
    assert (r.status_code, r.json()["error"]) == (413, "FILE_TOO_LARGE")
    r = attach(url, store, b"")
    assert (r.status_code, r.json()["error"]) == (422, "FILE_EMPTY")
    assert counts(url) == (1, 1, 1)


def test_the_gates_in_order(url: str, store: Any) -> None:
    r = attach(url, store, env="production")  # the real-data gate, while unset
    assert (r.status_code, r.json()["error"]) == (409, "CONFIG_NOT_SET")
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (1, %s, false, 'active', true, %s)""",
                  (Jsonb({"schema": "config/1", "sections": {
                      "real_patient_data_enabled": False,
                      "privacy_records": {"decision_record_id": "DR-1",
                                          "ver22_record_id": "VER22-1"}}}), TECH))  # fmt: skip
    r = attach(url, store, env="production")
    assert (r.status_code, r.json()["error"]) == (409, "REAL_DATA_DISABLED")
    consent(url, "{internal_qa}")  # the current reference no longer covers care
    r = attach(url, store)
    assert (r.status_code, r.json()["error"]) == (409, "CONSENT_REF_MISSING")
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now()""", (ADMIN,))  # fmt: skip
    r = attach(url, store)
    assert (r.status_code, r.json()["error"]) == (409, "CASE_ARCHIVED")
    assert counts(url) == (0, 0, 0) and gate(url) == "PRESCRIPTION_MISSING"


# --- roles, record, list -------------------------------------------------------------------------


def test_both_roles_attach_and_the_event_names_no_file(url: str, store: Any) -> None:
    first = attach(url, store, PDF, name="Иванов.pdf").json()
    second = attach(url, store, PNG, name="b.png", role="clinic_admin").json()
    assert second["attached_by"] == str(ADMIN)
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT e.object_id, e.user_id, s.summary_after FROM audit.audit_event e"
            " JOIN audit.audit_summary s ON s.seq = e.seq"
            " WHERE e.type = 'case.prescription_attached' ORDER BY e.seq"
        ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [(first["id"], TECH), (second["id"], ADMIN)]
    assert rows[0][2] == {"sha256": first["sha256"], "mime": "application/pdf",
                          "size_bytes": len(PDF)}  # fmt: skip
    assert "Иванов" not in str(rows)


def test_the_list_is_newest_first_and_readable_by_both_roles(url: str, store: Any) -> None:
    a = attach(url, store, PDF).json()
    b = attach(url, store, JPEG, name="b.jpg").json()
    for role in ("technician", "clinic_admin"):
        r = client(url, store, role=role).get(URL)
        assert r.status_code == 200
        assert [p["id"] for p in r.json()["prescriptions"]] == [b["id"], a["id"]]
    r = client(url, store).get("/api/v1/cases/J-0000009Z/prescriptions")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")


def test_bad_names_and_labels(url: str, store: Any) -> None:
    for name, label in (("a/b.pdf", None), ("a\x01.pdf", None), ("", None), ("x" * 256, None),
                        ("rx.pdf", ""), ("rx.pdf", "x" * 121), ("rx.pdf", "a\nb")):  # fmt: skip
        r = attach(url, store, name=name, label=label)
        assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID"), (name, label)
    assert counts(url) == (0, 0, 0)
