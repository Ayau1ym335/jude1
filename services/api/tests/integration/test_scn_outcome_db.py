"""IT-FN-SCN-10: tagging a scan's outcome on Postgres (TSK-SCN-10-B; DATA-17, DATA-22;
TC-DATA-17, TC-DATA-22).

Completion criterion: a rescanned tag without a reason category and a link to the superseding
scan is refused; every tag change is audited. accepted needs a passed gate; accepted_with_override
needs the FN-SCN-07 override of the current warning. Categories and thresholds are test-only
configuration (FN-CFG-07); synthetic fixtures (T4).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.cfg.schema import empty_document
from jude_api.domain.scn import gate, integrity, parse, size_check, units
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d5")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d6")
CASE = "J-0000006A"
DIGEST = "sha256:" + "7" * 64
T4 = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "T4" / "format_set"


@contextmanager
def role_conn(url: str, role: str = "app_rw") -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute(f"SET ROLE {role}")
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
                     VALUES (%s, 'active', %s)""", (CASE, TECH))  # fmt: skip
        c.execute(
            "INSERT INTO clinical.consent_ref (case_id, version, reference, document_date, scopes,"
            " created_by) VALUES (%s, 1, 'SOGL-1', '2026-11-30', '{care}', %s)",
            (CASE, TECH),
        )
    monkeypatch.setenv("JUDE_UPLOAD_MAX_BYTES", str(1 << 22))
    monkeypatch.setenv("JUDE_MAX_FACES", "1000")
    monkeypatch.setenv("JUDE_SELF_INTERSECTION_MAX_PAIRS", "1000000")
    return empty_db_url


@pytest.fixture
def store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path)


def api(url: str, store: Any, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with role_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH if role == "technician" else ADMIN, role=role, session_id="0" * 64,
        ui_session_id=None)  # fmt: skip
    app.dependency_overrides[blb.blob_store] = lambda: store
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    return TestClient(app, raise_server_exceptions=False)


def idem() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def work(url: str, store: Any) -> tuple[str, str]:
    """One worker iteration (production handlers), then the API's completion handler."""
    with role_conn(url, "worker_rw") as c:
        outcome = Worker(c, "w1", make_handlers(DIGEST), InlineExecutor(), 60.0,
                         store=store).run_once()  # fmt: skip
    handlers = {
        **parse.completion_handlers(),
        **units.completion_handlers(),
        **integrity.completion_handlers(),
        **size_check.completion_handlers(),
        **gate.completion_handlers(),
    }
    with role_conn(url) as c:
        done = completion.complete_one(c, handlers, lambda: datetime.now(UTC))
    assert done is not None
    return str(outcome), done[1]


def parsed_scan(url: str, store: Any, *, confirm_case: bool = True) -> str:
    data = (T4 / "sphere_binary.stl").read_bytes()
    r = api(url, store).post(f"/api/v1/cases/{CASE}/scans", params={"file_name": "head.stl"},
                             content=data, headers={**idem(),
                             "Content-Type": "application/octet-stream"})  # fmt: skip
    assert r.status_code == 202, r.text
    assert work(url, store) == ("succeeded", "applied")
    scan_id = str(r.json()["scan_id"])
    if confirm_case:
        c = api(url, store).post(f"/api/v1/scans/{scan_id}/confirm-case", json={"confirm": True},
                                 headers=idem())  # fmt: skip
        assert c.status_code == 200, c.text
    return scan_id


def mm_scan(url: str, store: Any, unit: str = "mm") -> str:
    """A scan confirmed in ``unit``; the mm completion queues the integrity report."""
    scan_id = parsed_scan(url, store)
    r = api(url, store).post(f"/api/v1/scans/{scan_id}/confirm-unit", json={"unit": unit},
                             headers=idem())  # fmt: skip
    assert r.status_code == 202, r.text
    assert work(url, store) == ("succeeded", "applied")  # scan.to_mm.v1
    return scan_id


CATEGORIES = [{"code": "scan_ok_visually", "name_ru": "Скан проверен визуально"},
              {"code": "rescan_impossible", "name_ru": "Повторный скан невозможен"}]  # fmt: skip
REASON = "Небольшие дефекты вне рабочей зоны шлема"


def configure(url: str, quality_gate: Any, categories: Any = CATEGORIES) -> None:
    doc = empty_document(test_only=True)  # every other section NOT_SET
    doc["sections"]["quality_gate"] = quality_gate
    doc["sections"]["reason_categories"] = categories
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (9, %s, true, 'active', false, %s)""",
                  (Jsonb(doc), ADMIN))  # fmt: skip


def rule(metric: str, threshold: float, action: str) -> dict[str, Any]:
    return {"metric": metric, "threshold": threshold, "action": action}


WARN = {"metrics": [rule("components", 0, "warn"), rule("boundary_edges", 0, "warn")]}


def gated(url: str, store: Any) -> str:
    scan_id = mm_scan(url, store)
    for _ in range(3):  # integrity, size check, then the gate
        assert work(url, store)[1] == "applied"
    return scan_id


def put(url: str, store: Any, scan_id: str, role: str = "technician",
        key: str | None = None, **body: Any) -> Any:  # fmt: skip
    headers = {"Idempotency-Key": key or str(uuid.uuid4())}
    return api(url, store, role).put(f"/api/v1/scans/{scan_id}/outcome", json=body,
                                     headers=headers)  # fmt: skip


def tagged(url: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_before, s.summary_after FROM audit.audit_event e"
            " JOIN audit.audit_summary s ON s.seq = e.seq"
            " WHERE e.type = 'scan.outcome_tagged' ORDER BY e.seq"
        ).fetchall()
    return [(dict(r[0]), dict(r[1])) for r in rows]


def two_scans(url: str, store: Any, quality_gate: Any) -> tuple[str, str]:
    configure(url, quality_gate)
    first = gated(url, store)
    second = gated(url, store)
    return first, second


PASS = {"metrics": [rule("components", 1, "warn")]}  # the sphere: 1 component
NONE: dict[str, str] = {"tag": "", "category": "", "superseding_scan_id": ""}


def test_completion_criterion_rescanned_needs_category_and_link(url: str, store: Any) -> None:
    first, second = two_scans(url, store, PASS)
    refusals = [
        ({"tag": "rescanned", "superseding_scan_id": second}, "CATEGORY_REQUIRED"),
        ({"tag": "rescanned", "category": " ", "superseding_scan_id": second},
         "CATEGORY_REQUIRED"),
        ({"tag": "rescanned", "category": "rescan_impossible"}, "REQUEST_INVALID"),
        ({"tag": "rescanned", "category": "other", "superseding_scan_id": second},
         "REQUEST_INVALID"),
        ({"tag": "rescanned", "category": "rescan_impossible", "superseding_scan_id": first},
         "REQUEST_INVALID"),  # itself
        ({"tag": "rescanned", "category": "rescan_impossible",
          "superseding_scan_id": str(uuid.uuid4())}, "REQUEST_INVALID"),
    ]  # fmt: skip
    for body, code in refusals:
        r = put(url, store, first, **body)
        assert r.status_code == 422 and r.json()["error"] == code, (body, r.text)
    assert tagged(url) == []
    ok = put(url, store, first, tag="rescanned", category="rescan_impossible",
             superseding_scan_id=second)  # fmt: skip
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert (body["tag"], body["category"], body["superseding_scan_id"]) == (
        "rescanned",
        "rescan_impossible",
        second,
    )
    assert body["config_version"] == 9 and body["tagged_by"] == str(TECH)
    assert tagged(url) == [(
        {"tag": None, "category": None, "superseding_scan_id": None},
        {"tag": "rescanned", "category": "rescan_impossible", "superseding_scan_id": second},
    )]  # fmt: skip


def test_the_link_is_to_a_scan_of_the_same_case(url: str, store: Any) -> None:
    first, _ = two_scans(url, store, PASS)
    with psycopg.connect(url) as c:  # a scan of another case
        c.execute("""INSERT INTO clinical."case" (case_id, status, created_by)
                     VALUES ('J-0000006B', 'active', %s)""", (TECH,))  # fmt: skip
        other = c.execute(
            """INSERT INTO geometry.scan (id, case_id, status, original_sha, file_name,
                   size_bytes, uploaded_by, uploaded_at)
               SELECT gen_random_uuid(), 'J-0000006B', 'uploaded', original_sha, file_name,
                      size_bytes, uploaded_by, uploaded_at FROM geometry.scan WHERE id = %s
               RETURNING id""", (first,)).fetchone()  # fmt: skip
    assert other is not None
    r = put(url, store, first, tag="rescanned", category="rescan_impossible",
            superseding_scan_id=str(other[0]))  # fmt: skip
    assert r.status_code == 422 and r.json()["gates"][0]["detail"] == "superseding_scan_id"


def test_every_tag_change_is_audited_and_a_repeat_is_not(url: str, store: Any) -> None:
    first, second = two_scans(url, store, PASS)
    assert put(url, store, first, tag="accepted").status_code == 200
    assert put(url, store, first, tag="accepted").status_code == 200  # the same: no event
    assert put(url, store, first, tag="rescanned", category="scan_ok_visually",
               superseding_scan_id=second).status_code == 200  # fmt: skip
    assert put(url, store, first, tag="accepted").status_code == 200
    changes = [(b["tag"], a["tag"]) for b, a in tagged(url)]
    assert changes == [(None, "accepted"), ("accepted", "rescanned"), ("rescanned", "accepted")]
    view = api(url, store, "clinic_admin").get(f"/api/v1/scans/{first}/outcome").json()
    assert view["tag"] == "accepted" and view["category"] is None
    assert view["superseding_scan_id"] is None and view["config_version"] is None


def test_accepted_needs_a_passed_gate(url: str, store: Any) -> None:
    for gate_cfg, state in (({"metrics": [rule("components", 0, "warn")]}, "warn"),
                            ({"metrics": [rule("components", 0, "block")]}, "block")):  # fmt: skip
        configure_version = gate_cfg
        with psycopg.connect(url) as c:
            c.execute("DELETE FROM governance.config_version")
        configure(url, configure_version)
        scan_id = gated(url, store)
        r = put(url, store, scan_id, tag="accepted")
        assert r.status_code == 409 and r.json()["gates"][0]["detail"] == f"gate {state}"
        # a block or a warning can still be recorded as rescanned
        assert put(url, store, scan_id, tag="rescanned", category="rescan_impossible",
                   superseding_scan_id=gated(url, store)).status_code == 200  # fmt: skip


def test_accepted_with_override_needs_the_override(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})
    scan_id = gated(url, store)
    r = put(url, store, scan_id, tag="accepted_with_override")
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "no override"
    o = api(url, store).post(f"/api/v1/scans/{scan_id}/gate-override",
                             json={"metrics": ["components"], "reason": REASON,
                                   "category": "scan_ok_visually"},
                             headers={"Idempotency-Key": str(uuid.uuid4())})  # fmt: skip
    assert o.status_code == 201
    other = gated(url, store)
    assert put(url, store, scan_id, tag="rescanned", category="rescan_impossible",
               superseding_scan_id=other).status_code == 200  # fmt: skip
    back = put(url, store, scan_id, tag="accepted_with_override")
    assert back.status_code == 200 and back.json()["tag"] == "accepted_with_override"


def test_details_only_for_rescanned(url: str, store: Any) -> None:
    first, second = two_scans(url, store, PASS)
    for body in ({"tag": "accepted", "category": "rescan_impossible"},
                 {"tag": "accepted", "superseding_scan_id": second}):  # fmt: skip
        r = put(url, store, first, **body)
        assert r.status_code == 422 and r.json()["error"] == "REQUEST_INVALID"


def test_only_after_the_gate_and_by_a_technician_on_a_writable_case(url: str, store: Any) -> None:
    configure(url, PASS)
    other = gated(url, store)  # a scan to link, processed first
    scan_id = mm_scan(url, store)  # the gate has no result yet
    r = put(url, store, scan_id, tag="accepted")
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "gate none"
    # even rescanned waits for the gate
    r = put(url, store, scan_id, tag="rescanned", category="rescan_impossible",
            superseding_scan_id=other)  # fmt: skip
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "gate none"
    for _ in range(3):
        assert work(url, store)[1] == "applied"
    assert put(url, store, scan_id, role="clinic_admin", tag="accepted").status_code == 403
    with psycopg.connect(url) as c:
        c.execute(
            """UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                      archived_at = now() WHERE case_id = %s""",
            (ADMIN, CASE),
        )
    r = put(url, store, scan_id, tag="accepted")
    assert r.status_code == 409 and r.json()["error"] == "CASE_ARCHIVED"
    assert tagged(url) == []


def test_unset_categories_refuse_rescanned(url: str, store: Any) -> None:
    configure(url, PASS, categories="NOT_SET")
    first = gated(url, store)
    second = gated(url, store)
    r = put(url, store, first, tag="rescanned", category="rescan_impossible",
            superseding_scan_id=second)  # fmt: skip
    assert r.status_code == 409 and r.json()["error"] == "CONFIG_NOT_SET"


def test_an_unknown_scan_is_not_found(url: str, store: Any) -> None:
    assert put(url, store, str(uuid.uuid4()), tag="accepted").status_code == 404
    r = api(url, store).get(f"/api/v1/scans/{uuid.uuid4()}/outcome")
    assert r.status_code == 404
