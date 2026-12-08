"""IT-FN-CAS-03: archive a case on Postgres (TSK-CAS-03-B; FR-003; TC-FR-003).

Completion criteria: no UI/API path removes a case object (no DELETE route on case objects; the
API role holds no DELETE grant on them); an archived case and its objects stay visible and are
not editable (409 CASE_ARCHIVED). Refusals: an approval without a released export, or an
active job -> ACTIVE_APPROVAL_IN_USE; archiving twice -> CASE_ARCHIVED; a technician -> 403.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from typing import Any
import uuid

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.main import create_app
from jude_api.platform import deps

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000c6")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000c7")
CASE = "J-0000C0C3"
ARCHIVE = f"/api/v1/cases/{CASE}/archive"
IDENTITY = [float(i % 5 == 0) for i in range(16)]
CASE_TABLES = ['clinical."case"', "clinical.consent_ref", "clinical.prescription",
               "clinical.scan_metadata", "geometry.scan", "geometry.landmark_set",
               "geometry.frame", "geometry.measurement_set", "geometry.measurement_value",
               "geometry.design", "geometry.design_version", "governance.approval",
               "governance.export", "data.artifact"]  # fmt: skip


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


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
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    seed_user(empty_db_url, TECH)
    with psycopg.connect(empty_db_url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES (%s, 'active', %s)""", (CASE, ADMIN))  # fmt: skip
    return empty_db_url


def client(url: str, role: str = "clinic_admin") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=ADMIN if role == "clinic_admin" else TECH, role=role, session_id="0" * 64,
        ui_session_id=None,
    )  # fmt: skip
    return TestClient(app, raise_server_exceptions=False)


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def one(c: psycopg.Connection[Any], sql: str, params: tuple[Any, ...]) -> Any:
    row = c.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def seed_approval(url: str, *, reapproval: bool = False) -> Any:
    """case -> scan -> frame -> config -> measurement set -> saved version -> approval."""
    with psycopg.connect(url) as c:
        scan = one(c, """INSERT INTO geometry.scan (case_id, status, original_sha, file_name,
                             size_bytes, uploaded_by) VALUES (%s, 'uploaded', %s, 'T1.stl', 84, %s)
                         RETURNING id""", (CASE, sha("scan"), TECH))  # fmt: skip
        frame = one(c, """INSERT INTO geometry.frame (scan_id, from_frame, to_frame, matrix, det,
                              provenance, created_by)
                          VALUES (%s, 'F_scan', 'F_anat', %s, 1.0, '{}', %s) RETURNING id""",
                    (scan, IDENTITY, TECH))  # fmt: skip
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (1, '{}', false, 'active', false, %s)
                     ON CONFLICT DO NOTHING""", (ADMIN,))  # fmt: skip
        ms = one(c, """INSERT INTO geometry.measurement_set (frame_id, config_version,
                           landmark_set_sha, source_mesh_sha, software_version, created_by)
                       VALUES (%s, 1, %s, %s, '0.0.0', %s) RETURNING id""",
                 (frame, sha("ls"), sha("mesh"), TECH))  # fmt: skip
        design = one(c, """INSERT INTO geometry.design (case_id, scan_id, frame_id, created_by)
                           VALUES (%s, %s, %s, %s) RETURNING id""",
                     (CASE, scan, frame, TECH))  # fmt: skip
        dv = one(c, """INSERT INTO geometry.design_version (design_id, number, status, scan_sha,
                           frame_id, config_version, params_sha, geometry_sha, created_by)
                       VALUES (%s, 1, 'draft', %s, %s, 1, %s, %s, %s) RETURNING id""",
                 (design, sha("scan"), frame, sha("params"), sha("geom"), TECH))  # fmt: skip
        c.execute("UPDATE geometry.design_version SET status = 'saved' WHERE id = %s", (dv,))
        approval = one(c, """INSERT INTO governance.approval (design_version_id, geometry_sha,
                                 params_sha, scan_sha, measurement_set_id, prescription_sha,
                                 checklist_version, checklist_answers, config_version,
                                 self_approval, statement_text, approver_id, approver_role,
                                 reapproval_required)
                             VALUES (%s, %s, %s, %s, %s, %s, 1, '{}', 1, false, 'statement', %s,
                                     'technician', %s) RETURNING id""",
                       (dv, sha("geom"), sha("params"), sha("scan"), ms, sha("rx"), TECH,
                        reapproval))  # fmt: skip
        return dv, approval


def release(url: str, dv: Any, approval: Any, *, released: bool = True) -> None:
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.export (design_version_id, approval_id, stl_sha,
                         manifest_sha, export_frame, reimport_passed, released, created_by)
                     VALUES (%s, %s, %s, %s, %s, true, %s, %s)""",
                  (dv, approval, sha("stl"), sha("man"), IDENTITY, released, TECH))  # fmt: skip


def events(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT case_id, user_id, role FROM audit.audit_event WHERE type = 'case.archived'"
        ).fetchall()]  # fmt: skip


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_no_path_removes_a_case_object(url: str) -> None:
    app = create_app(db_check=lambda: None, readiness_checks={})
    deletes = sorted(r.path for r in app.routes
                     if isinstance(r, APIRoute) and "DELETE" in (r.methods or set()))  # fmt: skip
    assert not [p for p in deletes if p.startswith("/api/v1/cases")], deletes
    with psycopg.connect(url) as c:
        granted = {t for t in CASE_TABLES if one(
            c, "SELECT has_table_privilege('app_rw', %s, 'DELETE')", (t,))}  # fmt: skip
    assert granted == set()


def test_completion_criterion_archived_case_is_visible_and_not_editable(url: str) -> None:
    api = client(url)
    assert api.put(f"/api/v1/cases/{CASE}/consent-ref", headers=key(),
                   json={"document_id": "D-1", "date": "2026-11-30", "scopes": ["care"]}
                   ).status_code == 200  # fmt: skip
    r = api.post(ARCHIVE, headers=key())
    assert r.status_code == 200, r.text
    assert (r.json()["case_id"], r.json()["status"]) == (CASE, "archived")
    assert events(url) == [(CASE, ADMIN, "clinic_admin")]

    contents = client(url, "technician").get(f"/api/v1/cases/{CASE}/contents")
    assert contents.status_code == 200 and contents.json()["case"]["status"] == "archived"
    assert client(url).get(f"/api/v1/cases/{CASE}/consent-ref").json()["current"]["version"] == 1
    listed = api.get("/api/v1/cases", params={"include_archived": True}).json()
    assert [c["case_id"] for c in listed] == [CASE] and api.get("/api/v1/cases").json() == []

    edit = api.put(f"/api/v1/cases/{CASE}/consent-ref", headers=key(),
                   json={"document_id": "D-2", "date": "2026-12-01",
                         "scopes": ["care"]})  # fmt: skip
    assert (edit.status_code, edit.json()["error"]) == (409, "CASE_ARCHIVED")
    again = api.post(ARCHIVE, headers=key())
    assert (again.status_code, again.json()["error"]) == (409, "CASE_ARCHIVED")


# --- in use --------------------------------------------------------------------------------------


def test_an_approval_without_released_export_blocks_archiving(url: str) -> None:
    dv, approval = seed_approval(url)
    r = client(url).post(ARCHIVE, headers=key())
    assert (r.status_code, r.json()["error"]) == (409, "ACTIVE_APPROVAL_IN_USE")
    assert [g["detail"] for g in r.json()["gates"]] == ["1 approval(s) not exported"]
    release(url, dv, approval, released=False)  # recorded but not released: still in use
    again = client(url).post(ARCHIVE, headers=key())
    assert (again.status_code, again.json()["error"]) == (409, "ACTIVE_APPROVAL_IN_USE")
    release(url, dv, approval)
    assert client(url).post(ARCHIVE, headers=key()).status_code == 200


def test_an_approval_needing_reapproval_does_not_block(url: str) -> None:
    seed_approval(url, reapproval=True)
    assert client(url).post(ARCHIVE, headers=key()).status_code == 200


@pytest.mark.parametrize(
    ("status", "blocks"),
    [("queued", True), ("running", True), ("succeeded", False), ("failed", False)],
)
def test_only_queued_or_running_jobs_block(url: str, status: str, blocks: bool) -> None:
    running = ("now() + interval '1 minute'", "'w1'") if status == "running" else ("NULL", "NULL")
    finished = "now()" if status in ("succeeded", "failed") else "NULL"
    error = "'X'" if status == "failed" else "NULL"
    with psycopg.connect(url) as c:
        c.execute(f"""INSERT INTO ops.job (type, status, payload, idempotent, case_id, requested_by,
                          lease_until, worker_id, finished_at, error_code)
                      VALUES ('test.v1', %s, '{{}}', true, %s, %s, {running[0]}, {running[1]},
                              {finished}, {error})""", (status, CASE, TECH))  # noqa: S608  # fmt: skip
    r = client(url).post(ARCHIVE, headers=key())
    if blocks:
        assert (r.status_code, r.json()["error"]) == (409, "ACTIVE_APPROVAL_IN_USE")
        assert [g["detail"] for g in r.json()["gates"]] == ["1 job(s) active"]
    else:
        assert r.status_code == 200, r.text


# --- refusals ------------------------------------------------------------------------------------


def test_only_the_clinic_admin_archives(url: str) -> None:
    r = client(url, "technician").post(ARCHIVE, headers=key())
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    assert events(url) == []


def test_unknown_case_is_not_found(url: str) -> None:
    r = client(url).post("/api/v1/cases/J-0000ZZZZ/archive", headers=key())
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")


def test_a_case_under_integrity_hold_can_still_be_archived(url: str) -> None:
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET integrity_hold_at = now(),
                         integrity_hold_sha = %s WHERE case_id = %s""",
                  (sha("x"), CASE))  # fmt: skip
    assert client(url).post(ARCHIVE, headers=key()).status_code == 200
