"""IT-FN-SCN-09: record and lock scan metadata on Postgres (TSK-SCN-09-B; DATA-01, FR-181;
TC-DATA-01, TC-FR-181).

Completion criteria: 'unknown' is stored explicitly; a PUT after the first measurement returns
METADATA_LOCKED; a correction is stored with its reason and linked to the original.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.main import create_app
from jude_api.platform import deps

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000f8")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000f9")
CASE = "J-00000063"
IDENTITY = [1.0 if i % 5 == 0 else 0.0 for i in range(16)]
RECORD = {"device": "Синтетический сканер", "software": "SynthScan", "software_version": "2.1",
          "operator": "unknown", "acquisition_date": "2026-11-30", "cap": "none",
          "posture": "unknown", "attempts": 2}  # fmt: skip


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
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (1, %s, true, 'active', false, %s)""",
                  (Jsonb({"schema": "config/1", "sections": {}}), ADMIN))  # fmt: skip
    return empty_db_url


def scan(url: str) -> uuid.UUID:
    sha = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    with psycopg.connect(url) as c:
        row = c.execute(
            """INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                   uploaded_by) VALUES (%s, 'uploaded', %s, 'x.stl', 84, %s) RETURNING id""",
            (CASE, sha, TECH),
        ).fetchone()  # fmt: skip
    assert row is not None
    return uuid.UUID(str(row[0]))


def measure(url: str, scan_id: uuid.UUID) -> None:
    """The first measurement set of the scan (FN-ANA, which locks the metadata)."""
    sha = hashlib.sha256(b"x").hexdigest()
    with psycopg.connect(url) as c:
        frame = c.execute(
            """INSERT INTO geometry.frame (scan_id, from_frame, to_frame, matrix, det, provenance,
                   created_by) VALUES (%s, 'F_scan', 'F_anat', %s, 1.0, '{}', %s) RETURNING id""",
            (scan_id, IDENTITY, TECH),
        ).fetchone()  # fmt: skip
        assert frame is not None
        c.execute(
            """INSERT INTO geometry.measurement_set (frame_id, config_version, landmark_set_sha,
                   source_mesh_sha, software_version, created_by)
               VALUES (%s, 1, %s, %s, '0.0.0', %s)""",
            (frame[0], sha, sha, TECH),
        )  # fmt: skip


def client(url: str, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    return TestClient(app, raise_server_exceptions=False)


def put(url: str, scan_id: uuid.UUID, body: Any, role: str = "technician") -> Any:
    return client(url, role).put(f"/api/v1/scans/{scan_id}/metadata", json=body,
                                 headers={"Idempotency-Key": str(uuid.uuid4())})  # fmt: skip


def correct(url: str, scan_id: uuid.UUID, body: Any) -> Any:
    return client(url).post(f"/api/v1/scans/{scan_id}/metadata-corrections", json=body,
                            headers={"Idempotency-Key": str(uuid.uuid4())})  # fmt: skip


def view(url: str, scan_id: uuid.UUID, role: str = "clinic_admin") -> dict[str, Any]:
    r = client(url, role).get(f"/api/v1/scans/{scan_id}/metadata")
    assert r.status_code == 200, r.text
    return dict(r.json())


def events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.metadata_changed' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def errors(r: Any) -> tuple[int, str, list[str]]:
    body = r.json()
    return r.status_code, body["error"], [g["detail"] for g in body.get("gates", [])]


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_unknown_is_stored_explicitly(url: str) -> None:
    s = scan(url)
    body = {**RECORD, "acquisition_date": "unknown", "attempts": "unknown"}
    r = put(url, s, body)
    assert r.status_code == 200, r.text
    assert r.json()["original"] == body == r.json()["effective"]
    with psycopg.connect(url) as c:
        row = c.execute("""SELECT operator, posture, acquisition_date, attempts, unknown_fields,
                                  acquisition_date_unknown, device
                             FROM clinical.scan_metadata WHERE scan_id = %s""",
                        (s,)).fetchone()  # fmt: skip
    assert row is not None
    assert row[:4] == (None, None, None, None) and row[6] == "Синтетический сканер"
    assert sorted(row[4]) == ["acquisition_date", "attempts", "operator", "posture"]
    assert row[5] is True
    with psycopg.connect(url) as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE clinical.scan_metadata SET device = NULL")  # NULL without 'unknown'


def test_completion_criterion_put_after_the_first_measurement_is_locked(url: str) -> None:
    s = scan(url)
    assert put(url, s, RECORD).status_code == 200
    assert view(url, s)["locked"] is False
    measure(url, s)
    assert view(url, s)["locked"] is True
    r = put(url, s, {**RECORD, "attempts": 3})
    assert errors(r) == (409, "METADATA_LOCKED", [str(s)])
    other = scan(url)  # locked even before anything was recorded
    measure(url, other)
    assert errors(put(url, other, RECORD))[1] == "METADATA_LOCKED"
    assert len(events(url)) == 1


def test_completion_criterion_a_correction_is_stored_with_reason_and_link(url: str) -> None:
    s = scan(url)
    put(url, s, RECORD)
    measure(url, s)
    r = correct(url, s, {"field": "attempts", "value": 3, "reason": "  Recount from the log  "})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["original"] == RECORD  # the original is kept
    assert v["effective"] == {**RECORD, "attempts": 3}
    (c,) = v["corrections"]
    assert (c["seq"], c["field"], c["value_before"], c["value_after"], c["reason"]) == (
        1, "attempts", 2, 3, "Recount from the log")  # fmt: skip
    assert c["corrected_by"] == str(TECH)
    correct(url, s, {"field": "operator", "value": "Оператор 1", "reason": "Rota"})
    correct(url, s, {"field": "acquisition_date", "value": "unknown", "reason": "Unclear"})
    v = view(url, s, "technician")
    assert [c["seq"] for c in v["corrections"]] == [1, 2, 3]
    assert (v["effective"]["operator"], v["effective"]["acquisition_date"]) == (
        "Оператор 1", "unknown")  # fmt: skip
    assert v["corrections"][2]["value_before"] == "2026-11-30"
    with psycopg.connect(url) as conn:  # linked to the original record
        assert conn.execute("SELECT count(*) FROM clinical.scan_metadata_correction"
                            " WHERE scan_id = %s", (s,)).fetchone() == (3,)  # fmt: skip
    assert events(url) == [
        {"kind": "recorded", "fields": list(RECORD)},
        {"kind": "correction", "fields": ["attempts"], "seq": 1},
        {"kind": "correction", "fields": ["operator"], "seq": 2},
        {"kind": "correction", "fields": ["acquisition_date"], "seq": 3},
    ]


# --- recording -----------------------------------------------------------------------------------


def test_replacing_names_the_changed_fields_and_the_same_record_is_no_change(url: str) -> None:
    s = scan(url)
    put(url, s, RECORD)
    put(url, s, RECORD)
    put(url, s, {**RECORD, "cap": "  soft cap ", "attempts": 1})
    assert view(url, s)["original"]["cap"] == "soft cap"
    assert events(url)[1:] == [{"kind": "replaced", "fields": ["cap", "attempts"]}]


@pytest.mark.parametrize(
    ("change", "code", "path"),
    [({"device": ""}, "REQUEST_INVALID", None), ({"device": "   "}, "REQUEST_INVALID", "/device"),
     ({"device": "x" * 201}, "FIELD_TOO_LONG", "/device"),
     ({"attempts": 0}, "REQUEST_INVALID", None), ({"attempts": True}, "REQUEST_INVALID", None),
     ({"attempts": "2"}, "REQUEST_INVALID", None),
     ({"acquisition_date": "30.11.2026"}, "REQUEST_INVALID", None),
     ({"posture": None}, "REQUEST_INVALID", None), ({"extra": 1}, "REQUEST_INVALID", None)],
)  # fmt: skip
def test_every_field_is_a_value_or_unknown(
    url: str, change: dict[str, Any], code: str, path: str | None
) -> None:
    s = scan(url)
    r = put(url, s, {**RECORD, **change})
    assert (r.status_code, r.json()["error"]) == (422, code), r.text
    if path is not None:
        assert [g["detail"] for g in r.json()["gates"]] == [path]
    missing = {k: v for k, v in RECORD.items() if k != "cap"}
    assert put(url, s, missing).json()["error"] == "REQUEST_INVALID"
    assert view(url, s)["recorded"] is False and events(url) == []


def test_200_characters_are_accepted(url: str) -> None:
    assert put(url, scan(url), {**RECORD, "device": "x" * 200}).status_code == 200


# --- corrections ---------------------------------------------------------------------------------


def test_corrections_need_a_locked_record_and_a_reason(url: str) -> None:
    s = scan(url)
    body = {"field": "attempts", "value": 3, "reason": "Recount"}
    assert errors(correct(url, s, body)) == (409, "ILLEGAL_STATE", ["no metadata"])
    put(url, s, RECORD)
    assert errors(correct(url, s, body)) == (409, "ILLEGAL_STATE", ["not locked"])
    measure(url, s)
    assert errors(correct(url, s, {**body, "reason": "  "})) == (
        422, "REQUEST_INVALID", ["/reason"])  # fmt: skip
    assert errors(correct(url, s, {**body, "reason": "r" * 501})) == (
        422, "FIELD_TOO_LONG", ["/reason"])  # fmt: skip
    assert errors(correct(url, s, {**body, "value": 0})) == (422, "REQUEST_INVALID", ["/value"])
    bad_date = {"field": "acquisition_date", "value": "2026-02-30", "reason": "r"}
    assert errors(correct(url, s, bad_date)) == (422, "REQUEST_INVALID", ["/value"])
    assert correct(url, s, {**body, "field": "x"}).json()["error"] == "REQUEST_INVALID"
    same = correct(url, s, {**body, "value": 2})  # the value already in effect
    assert same.status_code == 200 and same.json()["corrections"] == []
    assert len(events(url)) == 1


# --- roles, unknown scans, archived cases --------------------------------------------------------


def test_roles_unknown_scans_and_archived_cases(url: str) -> None:
    s = scan(url)
    r = put(url, s, RECORD, role="clinic_admin")
    assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    assert errors(put(url, uuid.uuid4(), RECORD))[:2] == (404, "NOT_FOUND")
    assert client(url).get(f"/api/v1/scans/{uuid.uuid4()}/metadata").status_code == 404
    assert view(url, s)["recorded"] is False
    with psycopg.connect(url) as c:
        c.execute("""UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                         archived_at = now()""", (ADMIN,))  # fmt: skip
    assert errors(put(url, s, RECORD))[:2] == (409, "CASE_ARCHIVED")


def test_corrections_are_append_only_for_the_application(url: str) -> None:
    s = scan(url)
    put(url, s, RECORD)
    measure(url, s)
    correct(url, s, {"field": "cap", "value": "soft", "reason": "r"})
    with app_conn(url) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE clinical.scan_metadata_correction SET reason = 'x'")
