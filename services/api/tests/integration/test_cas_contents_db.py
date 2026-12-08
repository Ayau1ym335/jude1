"""IT-FN-CAS-02: list cases and show case contents on Postgres (TSK-CAS-02-B; FR-004, UR-05,
STK-02, FR-194; TC-FR-004).

Completion criterion: for a seeded case with N objects the contents view shows exactly N rows
with all four fields (type, version, creator, UTC time). The seed holds one object of every
kind plus a second scan, and a second case whose objects must not appear.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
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

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
TECH = uuid.UUID("00000000-0000-4000-8000-0000000000a2")
CASES = "/api/v1/cases"
IDENTITY = [float(i % 5 == 0) for i in range(16)]
T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
KINDS = ["scan", "prescription", "landmark_set", "frame", "measurement_set", "design_version",
         "approval", "export"]  # fmt: skip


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
    return empty_db_url


def client(url: str, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None,
    )  # fmt: skip
    return TestClient(app, raise_server_exceptions=False)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def one(c: psycopg.Connection[Any], sql: str, params: tuple[Any, ...]) -> Any:
    row = c.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def make_case(c: psycopg.Connection[Any], case_id: str, ref: str | None, minute: int,
              status: str = "active") -> None:  # fmt: skip
    archived = (ADMIN, at(minute + 1)) if status == "archived" else (None, None)
    c.execute(
        """INSERT INTO clinical."case" (case_id, clinic_ref, status, archived_by, archived_at,
               created_by, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (case_id, ref, status, *archived, ADMIN, at(minute)),
    )


def seed_full_case(c: psycopg.Connection[Any], case_id: str) -> dict[str, str]:
    """One object of every kind (and a second scan); returns kind -> id of the first."""
    scan = one(c, """INSERT INTO geometry.scan (case_id, status, original_sha, file_name,
                         size_bytes, uploaded_by, uploaded_at)
                     VALUES (%s, 'uploaded', %s, 'T1.stl', 84, %s, %s) RETURNING id""",
               (case_id, sha("s1" + case_id), TECH, at(10)))  # fmt: skip
    one(c, """INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                  uploaded_by, uploaded_at) VALUES (%s, 'uploaded', %s, 'T1b.stl', 84, %s, %s)
              RETURNING id""", (case_id, sha("s2" + case_id), TECH, at(11)))  # fmt: skip
    rx = one(c, """INSERT INTO clinical.prescription (case_id, file_sha, file_name, mime,
                       size_bytes, attached_by, attached_at)
                   VALUES (%s, %s, 'rx.pdf', 'application/pdf', 10, %s, %s) RETURNING id""",
             (case_id, sha("rx" + case_id), ADMIN, at(12)))  # fmt: skip
    ls = one(c, """INSERT INTO geometry.landmark_set (scan_id, version, reference_topology_sha,
                       frame_definition_id, frame_definition_version, created_by, created_at)
                   VALUES (%s, 2, %s, 'FD-1', 1, %s, %s) RETURNING id""",
             (scan, sha("topo"), TECH, at(13)))  # fmt: skip
    frame = one(c, """INSERT INTO geometry.frame (scan_id, from_frame, to_frame, matrix, det,
                          provenance, created_by, created_at)
                      VALUES (%s, 'F_scan', 'F_anat', %s, 1.0, '{}', %s, %s) RETURNING id""",
                (scan, IDENTITY, TECH, at(14)))  # fmt: skip
    ms = one(c, """INSERT INTO geometry.measurement_set (frame_id, config_version,
                       landmark_set_sha, source_mesh_sha, software_version, created_by,
                       created_at) VALUES (%s, 1, %s, %s, '0.0.0', %s, %s) RETURNING id""",
             (frame, sha("ls"), sha("mesh"), TECH, at(15)))  # fmt: skip
    design = one(c, """INSERT INTO geometry.design (case_id, scan_id, frame_id, created_by)
                       VALUES (%s, %s, %s, %s) RETURNING id""",
                (case_id, scan, frame, TECH))  # fmt: skip
    dv = one(c, """INSERT INTO geometry.design_version (design_id, number, status, scan_sha,
                       frame_id, config_version, params_sha, geometry_sha, created_by,
                       created_at) VALUES (%s, 1, 'draft', %s, %s, 1, %s, %s, %s, %s)
                   RETURNING id""",
             (design, sha("scan"), frame, sha("params"), sha("geom"), TECH, at(16)))  # fmt: skip
    c.execute("UPDATE geometry.design_version SET status = 'saved' WHERE id = %s", (dv,))
    approval = one(c, """INSERT INTO governance.approval (design_version_id, geometry_sha,
                             params_sha, scan_sha, measurement_set_id, prescription_sha,
                             checklist_version, checklist_answers, config_version, self_approval,
                             statement_text, approver_id, approver_role, at_utc)
                         VALUES (%s, %s, %s, %s, %s, %s, 1, '{}', 1, false, 'statement', %s,
                                 'technician', %s) RETURNING id""",
                   (dv, sha("geom"), sha("params"), sha("scan"), ms, sha("rx"), TECH,
                    at(17)))  # fmt: skip
    export = one(c, """INSERT INTO governance.export (design_version_id, approval_id, stl_sha,
                           manifest_sha, export_frame, reimport_passed, released, created_by,
                           created_at) VALUES (%s, %s, %s, %s, %s, true, false, %s, %s)
                       RETURNING id""",
                 (dv, approval, sha("stl"), sha("man"), IDENTITY, TECH, at(18)))  # fmt: skip
    return {"scan": str(scan), "prescription": str(rx), "landmark_set": str(ls),
            "frame": str(frame), "measurement_set": str(ms), "design_version": str(dv),
            "approval": str(approval), "export": str(export)}  # fmt: skip


@pytest.fixture
def seeded(url: str) -> dict[str, str]:
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (1, %s, true, 'active', false, %s)""",
                  (Jsonb({"schema": "config/1", "sections": {"real_patient_data_enabled": False}}),
                   ADMIN))  # fmt: skip
        make_case(c, "J-00000AAA", "A-17/2026", 0)
        make_case(c, "J-00000BBB", "A-170", 1)
        make_case(c, "J-00000CCC", "b-5", 2, status="archived")
        ids = seed_full_case(c, "J-00000AAA")
        seed_full_case(c, "J-00000BBB")  # must not leak into AAA's contents
        for version, ref in enumerate(("CR-1", "CR-2"), start=1):
            c.execute("""INSERT INTO clinical.consent_ref (case_id, version, reference,
                             document_date, scopes, created_by)
                         VALUES ('J-00000AAA', %s, %s, '2026-11-30', '{care}', %s)""",
                      (version, ref, ADMIN))  # fmt: skip
    return ids


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_n_objects_give_n_rows_with_all_four_fields(
    url: str, seeded: dict[str, str]
) -> None:
    r = client(url).get(f"{CASES}/J-00000AAA/contents")
    assert r.status_code == 200, r.text
    objects = r.json()["objects"]
    assert len(objects) == 9  # 8 kinds + the second scan
    assert sorted(o["type"] for o in objects) == sorted([*KINDS, "scan"])
    for o in objects:
        assert o["type"] and o["version"] >= 1 and o["created_by"] and o["created_at"]
        assert o["created_at"].endswith("Z") or o["created_at"].endswith("+00:00")
    by_id = {o["id"]: o for o in objects}
    assert {k: by_id[v]["type"] for k, v in seeded.items()} == {k: k for k in seeded}
    assert by_id[seeded["landmark_set"]]["version"] == 2  # its own version
    assert by_id[seeded["prescription"]]["created_by"] == str(ADMIN)
    assert by_id[seeded["approval"]]["created_by_name"] == "Seeded test account"
    assert [o["created_at"] for o in objects] == sorted(o["created_at"] for o in objects)


def test_case_header_shows_consent_and_gate_state(url: str, seeded: dict[str, str]) -> None:
    header = client(url, "clinic_admin").get(f"{CASES}/J-00000AAA/contents").json()["case"]
    assert (header["case_id"], header["clinic_ref"], header["status"]) == (
        "J-00000AAA", "A-17/2026", "active")  # fmt: skip
    assert header["consent_references"] == 2 and header["real_patient_data_enabled"] is False
    assert header["config_version"] == 1 and header["created_by"] == str(ADMIN)
    with psycopg.connect(url) as c:
        c.execute("UPDATE governance.config_version SET state = 'superseded'")
    header = client(url).get(f"{CASES}/J-00000BBB/contents").json()["case"]
    assert (header["real_patient_data_enabled"], header["config_version"]) == ("NOT_SET", None)
    assert header["consent_references"] == 0


def test_unknown_case_is_not_found(url: str, seeded: dict[str, str]) -> None:
    r = client(url).get(f"{CASES}/J-0000ZZZZ/contents")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert client(url).get(f"{CASES}/not-a-case/contents").status_code == 422


# --- case list -----------------------------------------------------------------------------------


def ids(r: Any) -> list[str]:
    assert r.status_code == 200, r.text
    return [c["case_id"] for c in r.json()]


def test_list_active_first_newest_first(url: str, seeded: dict[str, str]) -> None:
    api = client(url)
    assert ids(api.get(CASES)) == ["J-00000BBB", "J-00000AAA"]
    assert ids(api.get(CASES, params={"include_archived": True})) == [
        "J-00000BBB", "J-00000AAA", "J-00000CCC"]  # fmt: skip
    assert ids(api.get(CASES, params={"limit": 1})) == ["J-00000BBB"]


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("J-00000AAA", ["J-00000AAA"]),  # exact
        ("j-00000a", ["J-00000AAA"]),  # prefix, any case
        ("A-17", ["J-00000BBB", "J-00000AAA"]),  # prefix of both clinic refs
        ("A-17/", ["J-00000AAA"]),
        ("a-17/2026", ["J-00000AAA"]),
        ("00000AAA", []),  # not a prefix
        ("%", []),  # wildcards are literal
        ("_-", []),
        ("B-5", []),  # archived: hidden unless asked for
    ],
)
def test_search_by_prefix_of_case_id_or_clinic_ref(
    url: str, seeded: dict[str, str], q: str, expected: list[str]
) -> None:
    assert ids(client(url).get(CASES, params={"q": q})) == expected


def test_archived_cases_are_found_when_asked(url: str, seeded: dict[str, str]) -> None:
    r = client(url).get(CASES, params={"q": "b-5", "include_archived": True})
    assert ids(r) == ["J-00000CCC"] and r.json()[0]["archived_at"] is not None


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"q": "x" * 65}])
def test_bad_list_parameters_are_request_invalid(
    url: str, seeded: dict[str, str], params: dict[str, Any]
) -> None:
    r = client(url).get(CASES, params=params)
    assert (r.status_code, r.json()["error"]) == (422, "REQUEST_INVALID")


def test_both_roles_read_cases(url: str, seeded: dict[str, str]) -> None:
    for role in ("technician", "clinic_admin"):
        assert client(url, role).get(CASES).status_code == 200
        assert client(url, role).get(f"{CASES}/J-00000AAA/contents").status_code == 200
