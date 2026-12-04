"""IT-FN-CFG-02: publish a configuration version on Postgres (TSK-CFG-02-B; FR-140, FR-141,
DATA-11, SEC-17; ALG-55).

Completion criteria: an edit creates version n+1 with its diff hash and an audit event; with the
optional switch on, a controlled change stays inactive until approved by another user. (The
export side, REAPPROVAL_REQUIRED, is in test_wsk_db.py, which has an approval to export.)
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
from jude_platform.jcs import jcs_bytes

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000e1")
DRAFT = "/api/v1/config/draft"


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


@pytest.fixture
def url(migrated_url: str, seed_user: Callable[..., None]) -> Iterator[str]:
    seed_user(migrated_url, TECH)
    yield migrated_url
    with psycopg.connect(migrated_url) as c:
        c.execute("DELETE FROM governance.config_draft")
        c.execute("UPDATE governance.config_version SET state = 'superseded'"
                  " WHERE state IN ('active', 'pending_approval')")  # fmt: skip


def client(url: str, *, env: str = "test") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH, role="technician", session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[config_safety.environment] = lambda: env
    return TestClient(app, raise_server_exceptions=False)


def key(**extra: str) -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4()), **extra}


def edit(api: TestClient, section: str, value: Any) -> dict[str, Any]:
    rev = api.get(DRAFT).json()["revision"]
    r = api.put(f"{DRAFT}/sections/{section}", json={"value": value},
                headers=key(**{"If-Match": f'"{rev}"'}))  # fmt: skip
    assert r.status_code == 200, r.text
    return dict(r.json())


def publish(api: TestClient, comment: str | None = None) -> Any:
    rev = api.get(DRAFT).json()["revision"]
    return api.post(f"{DRAFT}/publish", json={"comment": comment},
                    headers=key(**{"If-Match": f'"{rev}"'}))  # fmt: skip


def versions(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT version, state, controlled, diff, diff_sha FROM governance.config_version"
            " ORDER BY version").fetchall()]  # fmt: skip


def events(url: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as c:
        return [tuple(r) for r in c.execute(
            "SELECT e.object_id, s.summary_after FROM audit.audit_event e"
            " LEFT JOIN audit.audit_summary s ON s.seq = e.seq"
            " WHERE e.type = 'config.published' ORDER BY e.seq").fetchall()]  # fmt: skip


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_an_edit_creates_version_n_plus_1_with_diff_hash_and_event(
    url: str,
) -> None:
    api = client(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    edit(api, "time_zone", "Asia/Almaty")
    first = publish(api, "first clinic values")
    assert first.status_code == 201, first.text
    v1 = first.json()
    assert (v1["state"], v1["changed_sections"], v1["controlled"]) == ("active", ["time_zone"],
                                                                      False)  # fmt: skip
    assert api.get(DRAFT).json()["error"] == "NOT_FOUND"  # the draft is consumed

    api.post(DRAFT, json={"test_only": False}, headers=key())
    assert api.get(DRAFT).json()["base_version"] == v1["version"]
    edit(api, "reimport_tolerance_mm", 0.0001)
    v2 = publish(api).json()
    assert v2["version"] == v1["version"] + 1 and v2["controlled"] is True
    rows = {r[0]: r for r in versions(url)}
    assert rows[v1["version"]][1] == "superseded" and rows[v2["version"]][1] == "active"
    stored_diff = rows[v2["version"]][3]
    assert stored_diff == {"reimport_tolerance_mm": {"from": "NOT_SET", "to": 0.0001}}
    assert rows[v2["version"]][4] == hashlib.sha256(jcs_bytes(stored_diff)).hexdigest()
    assert v2["diff_sha"] == rows[v2["version"]][4]
    published = events(url)
    assert [e[0] for e in published][-2:] == [str(v1["version"]), str(v2["version"])]
    assert published[-1][1]["diff_sha"] == v2["diff_sha"]
    assert published[-1][1]["controlled"] is True


def test_completion_criterion_second_person_keeps_a_controlled_change_inactive(url: str) -> None:
    api = client(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    edit(api, "second_person_config_approval", True)
    base = publish(api).json()  # the switch itself is not a controlled section
    assert base["state"] == "active"

    api.post(DRAFT, json={"test_only": False}, headers=key())
    edit(api, "time_zone", "UTC")
    plain = publish(api).json()  # not controlled: active at once
    assert plain["state"] == "active"

    api.post(DRAFT, json={"test_only": False}, headers=key())
    edit(api, "reimport_tolerance_mm", 0.0002)
    pending = publish(api).json()
    assert (pending["state"], pending["controlled"]) == ("pending_approval", True)
    states = {r[0]: r[1] for r in versions(url)}
    assert states[plain["version"]] == "active"  # still in force
    assert states[pending["version"]] == "pending_approval"
    assert pending["reapproval_flagged"] == 0  # nothing changes until it is approved


# --- refusals -------------------------------------------------------------------------------------


def test_privacy_records_are_required_to_enable_real_data(url: str) -> None:
    api = client(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    edit(api, "real_patient_data_enabled", True)
    r = publish(api)
    assert (r.status_code, r.json()["error"]) == (422, "PRIVACY_RECORD_REQUIRED")
    assert [g["detail"] for g in r.json()["gates"]] == ["/sections/privacy_records"]
    edit(api, "privacy_records", {"decision_record_id": "DR-1", "ver22_record_id": "VER22-1"})
    ok = publish(api)
    assert ok.status_code == 201 and ok.json()["controlled"] is True


def test_concurrent_publication_is_a_version_conflict(url: str) -> None:
    api = client(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    edit(api, "time_zone", "UTC")
    with psycopg.connect(url) as c:  # someone published since the draft was made
        nxt = c.execute("SELECT coalesce(max(version), 0) + 1 FROM governance.config_version"
                        ).fetchone()  # fmt: skip
        assert nxt is not None
        c.execute(
            """INSERT INTO governance.config_version (version, document, test_only, state,
                   controlled, published_by)
               SELECT %s, document, false, 'active', false, %s FROM governance.config_draft""",
            (nxt[0], TECH),
        )
    r = publish(api)
    assert (r.status_code, r.json()["error"]) == (409, "VERSION_CONFLICT")
    stale = api.post(f"{DRAFT}/publish", json={}, headers=key(**{"If-Match": '"999"'}))
    assert stale.json()["error"] == "VERSION_CONFLICT"
    missing = api.post(f"{DRAFT}/publish", json={}, headers=key())
    assert missing.json()["error"] == "IF_MATCH_REQUIRED"


def test_test_only_drafts_are_never_published_in_production(url: str) -> None:
    client(url).post(DRAFT, json={"test_only": True}, headers=key())
    r = publish(client(url, env="production"))
    assert (r.status_code, r.json()["error"]) == (422, "TEST_ONLY_VALUE")
    assert publish(client(url)).status_code == 201  # a test stack may


def test_publishing_needs_an_open_draft(url: str) -> None:
    api = client(url)
    assert api.post(f"{DRAFT}/publish", json={}, headers=key(**{"If-Match": '"1"'})
                    ).json()["error"] == "NOT_FOUND"  # fmt: skip
