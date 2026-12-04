"""IT-FN-CFG-01: the configuration draft on Postgres (TSK-CFG-01-B; FR-140, DATA-22, INV-12).

Completion criterion: every key of a new installation starts NOT_SET. Also: one open draft,
copy of the active version, If-Match on the revision, CONFIG_SCHEMA with JSON pointers,
TEST_ONLY_VALUE in production, technician only, and no audit event per draft edit.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.cfg.schema import NOT_SET, SECTIONS, empty_document
from jude_api.main import create_app
from jude_api.platform import config_safety, deps

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000f1")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000f2")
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
    seed_user(migrated_url, ADMIN, role="clinic_admin")
    yield migrated_url
    with psycopg.connect(migrated_url) as c:
        c.execute("DELETE FROM governance.config_draft")
        c.execute(
            "UPDATE governance.config_version SET state = 'superseded' WHERE state = 'active'"
        )


def client(url: str, *, role: str = "technician", env: str = "test") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    user = TECH if role == "technician" else ADMIN
    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=user, role=role, session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[config_safety.environment] = lambda: env
    return TestClient(app, raise_server_exceptions=False)


def key(**extra: str) -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4()), **extra}


def audit_count(url: str) -> int:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT count(*) FROM audit.audit_event").fetchone()
    assert row is not None
    return int(row[0])


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_a_new_installation_starts_with_every_key_not_set(url: str) -> None:
    api = client(url)
    assert api.get(DRAFT).json()["error"] == "NOT_FOUND"
    r = api.post(DRAFT, json={"test_only": False}, headers=key())
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["base_version"] is None and d["revision"] == 1
    assert d["document"] == empty_document(test_only=False)
    assert set(d["document"]["sections"].values()) == {NOT_SET}
    assert d["changed_sections"] == sorted(SECTIONS)  # nothing is active: all differ
    schema = api.get("/api/v1/config/schema").json()
    assert '"default"' not in str(schema).replace("'", '"')


# --- draft lifecycle ------------------------------------------------------------------------------


def test_one_open_draft_and_its_etag(url: str) -> None:
    api = client(url)
    first = api.post(DRAFT, json={"test_only": False}, headers=key()).json()
    again = api.post(DRAFT, json={"test_only": True}, headers=key()).json()
    assert again["id"] == first["id"] and again["document"]["test_only"] is False
    got = api.get(DRAFT)
    assert got.headers["etag"] == '"1"' and got.json()["id"] == first["id"]


def test_edit_a_section_with_if_match(url: str) -> None:
    api = client(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    path = f"{DRAFT}/sections/reimport_tolerance_mm"
    ok = api.put(path, json={"value": 0.0001}, headers=key(**{"If-Match": '"1"'}))
    assert ok.status_code == 200, ok.text
    assert ok.json()["revision"] == 2
    assert ok.json()["document"]["sections"]["reimport_tolerance_mm"] == 0.0001
    stale = api.put(path, json={"value": 0.0002}, headers=key(**{"If-Match": '"1"'}))
    assert (stale.status_code, stale.json()["error"]) == (409, "VERSION_CONFLICT")
    missing = api.put(path, json={"value": 0.0002}, headers=key())
    assert (missing.status_code, missing.json()["error"]) == (428, "IF_MATCH_REQUIRED")
    back = api.put(path, json={"value": NOT_SET}, headers=key(**{"If-Match": '"2"'}))
    assert back.json()["document"]["sections"]["reimport_tolerance_mm"] == NOT_SET


def test_schema_violations_answer_config_schema_with_pointers(url: str) -> None:
    api = client(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    bad = {"min": [3, 1, 1], "max": [2, 2]}
    r = api.put(f"{DRAFT}/sections/plausible_bbox_mm", json={"value": bad},
                headers=key(**{"If-Match": '"1"'}))  # fmt: skip
    assert (r.status_code, r.json()["error"]) == (422, "CONFIG_SCHEMA")
    assert [g["detail"] for g in r.json()["gates"]] == ["/sections/plausible_bbox_mm/max"]
    mirror = {"definition_ref": "t", "axes": ["+y", "+x", "+z"], "origin_offset_mm": [0, 0, 0]}
    r = api.put(f"{DRAFT}/sections/export_frame", json={"value": mirror},
                headers=key(**{"If-Match": '"1"'}))  # fmt: skip
    assert [g["detail"] for g in r.json()["gates"]] == ["/sections/export_frame/axes"]
    assert api.get(DRAFT).json()["revision"] == 1  # nothing was stored
    unknown = api.put(f"{DRAFT}/sections/colour", json={"value": 1},
                      headers=key(**{"If-Match": '"1"'}))  # fmt: skip
    assert unknown.status_code == 422 and unknown.json()["error"] == "REQUEST_INVALID"


def test_a_draft_copies_the_active_version(url: str) -> None:
    doc = empty_document(test_only=False)
    doc["sections"]["time_zone"] = "Asia/Almaty"
    with psycopg.connect(url) as c:
        c.execute(
            """INSERT INTO governance.config_version (version, document, test_only, state,
                   controlled, published_by)
               VALUES (41, %s, false, 'active', false, %s)""",
            (Jsonb(doc), TECH),
        )
    api = client(url)
    d = api.post(DRAFT, json={"test_only": False}, headers=key()).json()
    assert d["base_version"] == 41 and d["document"] == doc and d["changed_sections"] == []
    r = api.put(f"{DRAFT}/sections/time_zone", json={"value": "UTC"},
                headers=key(**{"If-Match": '"1"'}))  # fmt: skip
    assert r.json()["changed_sections"] == ["time_zone"]


# --- refusals -------------------------------------------------------------------------------------


def test_test_only_drafts_are_refused_in_production(url: str) -> None:
    prod = client(url, env="production")
    r = prod.post(DRAFT, json={"test_only": True}, headers=key())
    assert (r.status_code, r.json()["error"]) == (422, "TEST_ONLY_VALUE")
    assert prod.get(DRAFT).json()["error"] == "NOT_FOUND"  # nothing was created
    client(url).post(DRAFT, json={"test_only": True}, headers=key())  # a test stack may
    edit = prod.put(f"{DRAFT}/sections/time_zone", json={"value": "UTC"},
                    headers=key(**{"If-Match": '"1"'}))  # fmt: skip
    assert (edit.status_code, edit.json()["error"]) == (422, "TEST_ONLY_VALUE")
    ok = prod.post(DRAFT, json={"test_only": False}, headers=key())  # the open draft is returned
    assert ok.status_code == 201 and ok.json()["document"]["test_only"] is True


def test_technician_only(url: str) -> None:
    admin = client(url, role="clinic_admin")
    for r in (admin.get(DRAFT), admin.get("/api/v1/config/schema"),
              admin.post(DRAFT, json={"test_only": False}, headers=key())):  # fmt: skip
        assert (r.status_code, r.json()["error"]) == (403, "ROLE_FORBIDDEN")


def test_draft_edits_are_not_audited(url: str) -> None:  # FN-CFG-01 step 4
    api = client(url)
    before = audit_count(url)
    api.post(DRAFT, json={"test_only": False}, headers=key())
    api.put(f"{DRAFT}/sections/time_zone", json={"value": "UTC"},
            headers=key(**{"If-Match": '"1"'}))  # fmt: skip
    assert audit_count(url) == before
