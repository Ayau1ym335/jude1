"""IT-FN-CFG-03: second-person decision on a configuration version, on Postgres (TSK-CFG-03-B;
FR-141, DEC-020; TC-FR-141).

Completion criterion: an author approving their own pending version is refused. Also: another
technician's approval activates it and runs FN-CFG-02 step 5; a refusal keeps it inactive with
the reason; NOT_PENDING, NOT_FOUND and a stale pending version (VERSION_CONFLICT).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.main import create_app
from jude_api.platform import config_safety, deps

pytestmark = pytest.mark.integration

AUTHOR = uuid.UUID("00000000-0000-4000-8000-0000000000f1")
SECOND = uuid.UUID("00000000-0000-4000-8000-0000000000f2")
DRAFT = "/api/v1/config/draft"
VERSIONS = "/api/v1/config/versions"
IDENTITY = [float(i % 5 == 0) for i in range(16)]  # row-major 4x4 identity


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
    seed_user(empty_db_url, AUTHOR, SECOND)
    return empty_db_url


def client(url: str, user: uuid.UUID, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=user, role=role, session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    return TestClient(app, raise_server_exceptions=False)


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def publish_change(api: TestClient, section: str, value: Any) -> dict[str, Any]:
    api.post(DRAFT, json={"test_only": False}, headers=key())
    rev = api.get(DRAFT).json()["revision"]
    r = api.put(f"{DRAFT}/sections/{section}", json={"value": value},
                headers={**key(), "If-Match": f'"{rev}"'})  # fmt: skip
    assert r.status_code == 200, r.text
    r = api.post(f"{DRAFT}/publish", json={}, headers={**key(), "If-Match": f'"{rev + 1}"'})
    assert r.status_code == 201, r.text
    return dict(r.json())


def decide(api: TestClient, version: int, decision: str, reason: str | None = None) -> Any:
    return api.post(f"{VERSIONS}/{version}/approve",
                    json={"decision": decision, "reason": reason}, headers=key())  # fmt: skip


def pending_setup(url: str) -> tuple[int, int]:
    """Switch on (active version), then the author's controlled change waiting for a decision."""
    author = client(url, AUTHOR)
    base = publish_change(author, "second_person_config_approval", True)
    pending = publish_change(author, "reimport_tolerance_mm", 0.0001)
    assert (base["state"], pending["state"]) == ("active", "pending_approval")
    return base["version"], pending["version"]


def rows(url: str, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(sql, params).fetchall()]


def state(url: str, version: int) -> tuple[Any, ...]:
    return rows(url, "SELECT state, decided_by, decision_reason FROM governance.config_version"
                     " WHERE version = %s", (version,))[0]  # fmt: skip


def cfg_events(url: str) -> list[tuple[Any, ...]]:
    return rows(url, """SELECT e.type, e.user_id, e.object_id, s.summary_after
                          FROM audit.audit_event e LEFT JOIN audit.audit_summary s ON s.seq = e.seq
                         WHERE e.type LIKE 'config.approv%%' ORDER BY e.seq""")  # fmt: skip


def seed_approval(url: str, config_version: int) -> uuid.UUID:
    """A DATA-05 approval under ``config_version`` (its gates belong to FN-REV-04)."""

    def sha(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES ('J-0C0FA001', 'active', %s)""", (AUTHOR,))  # fmt: skip
        one = c.execute(
            """INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                   uploaded_by) VALUES ('J-0C0FA001', 'uploaded', %s, 'T1.stl', 84, %s)
               RETURNING id""",
            (sha("scan"), AUTHOR),
        ).fetchone()
        assert one is not None
        scan = one[0]
        one = c.execute(
            """INSERT INTO geometry.frame (scan_id, from_frame, to_frame, matrix, det,
                   provenance, created_by) VALUES (%s, 'F_scan', 'F_anat', %s, 1.0, '{}', %s)
               RETURNING id""",
            (scan, IDENTITY, AUTHOR),
        ).fetchone()
        assert one is not None
        frame = one[0]
        one = c.execute(
            """INSERT INTO geometry.measurement_set (frame_id, config_version, landmark_set_sha,
                   source_mesh_sha, software_version, created_by)
               VALUES (%s, %s, %s, %s, '0.0.0', %s) RETURNING id""",
            (frame, config_version, sha("landmarks"), sha("mesh"), AUTHOR),
        ).fetchone()
        assert one is not None
        measurements = one[0]
        one = c.execute(
            """INSERT INTO geometry.design (case_id, scan_id, frame_id, created_by)
               VALUES ('J-0C0FA001', %s, %s, %s) RETURNING id""",
            (scan, frame, AUTHOR),
        ).fetchone()
        assert one is not None
        one = c.execute(
            """INSERT INTO geometry.design_version (design_id, number, status, scan_sha, frame_id,
                   config_version, params_sha, geometry_sha, created_by)
               VALUES (%s, 1, 'draft', %s, %s, %s, %s, %s, %s) RETURNING id""",
            (one[0], sha("scan"), frame, config_version, sha("params"), sha("geom"), AUTHOR),
        ).fetchone()
        assert one is not None
        one = c.execute(
            """INSERT INTO governance.approval (design_version_id, geometry_sha, params_sha,
                   scan_sha, measurement_set_id, prescription_sha, checklist_version,
                   checklist_answers, config_version, self_approval, statement_text,
                   approver_id, approver_role)
               VALUES (%s, %s, %s, %s, %s, %s, 1, '{}', %s, false, 'test statement', %s,
                       'technician') RETURNING id""",
            (one[0], sha("geom"), sha("params"), sha("scan"), measurements, sha("rx"),
             config_version, AUTHOR),
        ).fetchone()  # fmt: skip
        assert one is not None
        return uuid.UUID(str(one[0]))


def reapproval(url: str, approval: uuid.UUID) -> bool:
    return bool(rows(url, "SELECT reapproval_required FROM governance.approval WHERE id = %s",
                     (approval,))[0][0])  # fmt: skip


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_author_approving_own_pending_version_is_refused(url: str) -> None:
    _, pending = pending_setup(url)
    for decision, reason in (("approve", None), ("refuse", "own change")):
        r = decide(client(url, AUTHOR), pending, decision, reason)
        assert (r.status_code, r.json()["error"]) == (403, "SELF_APPROVAL_FORBIDDEN")
    assert state(url, pending) == ("pending_approval", None, None)  # nothing decided
    refused = cfg_events(url)  # each refusal is recorded although the request failed
    assert [(e[0], e[1], e[2]) for e in refused] == [
        ("config.approval_refused", AUTHOR, str(pending))
    ] * 2
    assert refused[0][3] == {"cause": "self_approval", "state": "pending_approval"}


# --- approve / refuse ----------------------------------------------------------------------------


def test_second_person_approval_activates_and_flags_older_approvals(url: str) -> None:
    base, pending = pending_setup(url)
    approval = seed_approval(url, base)
    assert not reapproval(url, approval)  # publishing a pending change flags nothing

    r = decide(client(url, SECOND), pending, "approve")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["version"], body["state"], body["reapproval_flagged"]) == (pending, "active", 1)
    assert state(url, pending) == ("active", SECOND, None)
    assert state(url, base)[0] == "superseded"
    assert reapproval(url, approval)  # FN-CFG-02 step 5, export gate E4
    approved = cfg_events(url)[-1]
    assert (approved[0], approved[1], approved[2]) == ("config.approved", SECOND, str(pending))
    assert approved[3]["diff_sha"] == body["diff_sha"]

    again = decide(client(url, SECOND), pending, "approve")
    assert (again.status_code, again.json()["error"]) == (409, "NOT_PENDING")


def test_a_refused_version_stays_inactive_with_its_reason(url: str) -> None:
    base, pending = pending_setup(url)
    approval = seed_approval(url, base)
    r = decide(client(url, SECOND), pending, "refuse", "Значение не согласовано")
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["reapproval_flagged"]) == ("refused", 0)
    assert state(url, pending) == ("refused", SECOND, "Значение не согласовано")
    assert state(url, base)[0] == "active"  # still in force
    assert not reapproval(url, approval)
    last = cfg_events(url)[-1]
    assert (last[0], last[1], last[3]["cause"]) == ("config.approval_refused", SECOND, "declined")
    assert "Значение" not in str(last[3])  # free text stays in the version row, not the event
    late = decide(client(url, SECOND), pending, "approve")
    assert (late.status_code, late.json()["error"]) == (409, "NOT_PENDING")


def test_a_refusal_needs_a_reason(url: str) -> None:
    _, pending = pending_setup(url)
    for reason in (None, "   "):
        r = decide(client(url, SECOND), pending, "refuse", reason)
        assert r.status_code == 422, r.text
    assert state(url, pending)[0] == "pending_approval"


# --- refusals ------------------------------------------------------------------------------------


def test_an_active_version_is_not_pending(url: str) -> None:
    base, _ = pending_setup(url)
    r = decide(client(url, SECOND), base, "approve")
    assert (r.status_code, r.json()["error"]) == (409, "NOT_PENDING")


def test_an_unknown_version_is_not_found(url: str) -> None:
    r = decide(client(url, SECOND), 999, "approve")
    assert (r.status_code, r.json()["error"]) == (404, "NOT_FOUND")
    assert client(url, SECOND).get(f"{VERSIONS}/999").json()["error"] == "NOT_FOUND"


def test_a_pending_version_overtaken_by_a_later_publication_is_a_conflict(url: str) -> None:
    """The pending document lacks the later version's change; approving it would drop it."""
    _, pending = pending_setup(url)
    later = publish_change(client(url, AUTHOR), "time_zone", "UTC")  # not controlled: active
    assert later["state"] == "active"
    r = decide(client(url, SECOND), pending, "approve")
    assert (r.status_code, r.json()["error"]) == (409, "VERSION_CONFLICT")
    assert state(url, pending)[0] == "pending_approval"
    assert state(url, later["version"])[0] == "active"
    refused = decide(client(url, SECOND), pending, "refuse", "superseded by a later version")
    assert refused.json()["state"] == "refused"  # it can still be closed


def test_only_technicians_decide(url: str) -> None:
    _, pending = pending_setup(url)
    for role in ("clinic_admin",):
        r = decide(client(url, SECOND, role), pending, "approve")
        assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")
    assert state(url, pending)[0] == "pending_approval"


def test_a_replayed_decision_returns_the_same_answer(url: str) -> None:
    _, pending = pending_setup(url)
    api, headers = client(url, SECOND), key()
    body = {"decision": "approve", "reason": None}
    first = api.post(f"{VERSIONS}/{pending}/approve", json=body, headers=headers)
    second = api.post(f"{VERSIONS}/{pending}/approve", json=body, headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert len([e for e in cfg_events(url) if e[0] == "config.approved"]) == 1


# --- version views -------------------------------------------------------------------------------


def test_versions_show_the_diff_publisher_and_decision(url: str) -> None:
    base, pending = pending_setup(url)
    decide(client(url, SECOND), pending, "refuse", "not agreed")
    api = client(url, SECOND)
    listed = api.get(VERSIONS).json()
    assert [v["version"] for v in listed] == [pending, base]  # newest first
    assert listed[0]["state"] == "refused" and listed[0]["base_version"] == base
    detail = api.get(f"{VERSIONS}/{pending}").json()
    assert detail["diff"] == {"reimport_tolerance_mm": {"from": "NOT_SET", "to": 0.0001}}
    assert detail["changed_sections"] == ["reimport_tolerance_mm"]
    assert (detail["published_by"], detail["decided_by"]) == (str(AUTHOR), str(SECOND))
    assert detail["decision_reason"] == "not agreed"
