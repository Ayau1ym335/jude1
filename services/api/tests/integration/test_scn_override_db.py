"""IT-FN-SCN-07: overriding a quality-gate warning on Postgres (TSK-SCN-07-B; SAF-05, DATA-22,
DATA-17, FR-014; TC-SAF-05, TC-DATA-22, TC-DATA-17, TC-FR-014).

Completion criterion: an override without a reason is refused; with a reason it is recorded and
its audit event carries the category. Only a current warning can be overridden, never a block;
the override tags the scan accepted_with_override (DATA-17); the steps after the gate are allowed
only on a pass or an overridden warning (``ensure_gate_allows``). Every threshold and category
here is a test-only configuration (FN-CFG-07); synthetic fixtures (T4).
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
from jude_api.domain.scn.gate import ensure_gate_allows
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_api.platform.errors import ApiError
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d5")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d6")
CASE = "J-00000069"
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


def override(url: str, store: Any, scan_id: str, role: str = "technician",
             key: str | None = None, **body: Any) -> Any:  # fmt: skip
    payload = {"metrics": ["components"], "reason": REASON, "category": "scan_ok_visually"}
    headers = {"Idempotency-Key": key or str(uuid.uuid4())}
    return api(url, store, role).post(f"/api/v1/scans/{scan_id}/gate-override",
                                      json={**payload, **body}, headers=headers)  # fmt: skip


def events(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'scan.gate_override' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def tag(url: str, scan_id: str) -> Any:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT outcome_tag, outcome_tagged_by FROM geometry.scan WHERE id = %s",
                        (scan_id,)).fetchone()  # fmt: skip
    return row


def allows(url: str, scan_id: str) -> str:
    with role_conn(url) as c:
        try:
            ensure_gate_allows(c, scan_id)
        except ApiError as e:
            return e.code
    return "allowed"


def test_completion_criterion_no_reason_refused_reason_recorded_with_category(
    url: str, store: Any
) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})
    scan_id = gated(url, store)
    assert allows(url, scan_id) == "GATE_NOT_PASSED"  # a warning holds the next steps
    short = override(url, store, scan_id, reason="  слишком  ")  # 9 characters once trimmed
    assert short.status_code == 422 and short.json()["error"] == "REASON_TOO_SHORT"
    blank = override(url, store, scan_id, reason="")
    assert blank.status_code == 422 and blank.json()["error"] == "REASON_TOO_SHORT"
    assert events(url) == [] and tag(url, scan_id) == (None, None)
    r = override(url, store, scan_id)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["metrics"] == ["components"] and body["category"] == "scan_ok_visually"
    assert body["outcome_tag"] == "accepted_with_override" and body["config_version"] == 9
    (event,) = events(url)
    assert event == {"override_id": body["id"], "metrics": ["components"],
                     "category": "scan_ok_visually", "gate_config_version": 9,
                     "categories_config_version": 9,
                     "outcome_tag": "accepted_with_override"}  # fmt: skip
    assert REASON not in str(event)  # the reason text stays in the override row
    with psycopg.connect(url) as c:
        stored = c.execute("SELECT reason FROM geometry.gate_override WHERE id = %s",
                           (body["id"],)).fetchone()  # fmt: skip
    assert stored == (REASON,)
    assert tag(url, scan_id) == ("accepted_with_override", TECH)
    view = api(url, store).get(f"/api/v1/scans/{scan_id}/quality-gate").json()
    assert view["state"] == "warn" and view["override"]["id"] == body["id"]
    assert allows(url, scan_id) == "allowed"


def test_category_is_required_and_from_the_clinic_list(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})
    scan_id = gated(url, store)
    for category, code in ((None, "CATEGORY_REQUIRED"), ("  ", "CATEGORY_REQUIRED"),
                           ("other", "REQUEST_INVALID")):  # fmt: skip
        r = override(url, store, scan_id, category=category)
        assert r.status_code == 422 and r.json()["error"] == code, r.text
    assert events(url) == []


def test_every_warned_metric_is_acknowledged(url: str, store: Any) -> None:
    configure(url, WARN)
    scan_id = gated(url, store)
    view = api(url, store).get(f"/api/v1/scans/{scan_id}/quality-gate").json()
    warned = sorted(m["metric"] for m in view["per_metric"] if m["result"] == "warn")
    assert warned == ["components"]  # the closed sphere has no boundary edges
    for metrics in (["boundary_edges"], ["components", "boundary_edges"],
                    ["components", "components"]):  # fmt: skip
        r = override(url, store, scan_id, metrics=metrics)
        assert r.status_code == 422 and r.json()["gates"][0]["detail"] == "metrics", r.text
    assert override(url, store, scan_id, metrics=["components"]).status_code == 201


def test_a_block_cannot_be_overridden(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "block")]})
    scan_id = gated(url, store)
    r = override(url, store, scan_id)
    assert r.status_code == 409 and r.json()["error"] == "GATE_BLOCKED"
    assert allows(url, scan_id) == "GATE_BLOCKED"
    assert events(url) == [] and tag(url, scan_id) == (None, None)


def test_only_a_current_warning_can_be_overridden(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 1, "warn")]})  # 1 component: pass
    scan_id = gated(url, store)
    r = override(url, store, scan_id)
    assert r.status_code == 409 and r.json()["error"] == "ILLEGAL_STATE"
    assert r.json()["gates"][0]["detail"] == "gate pass"
    assert allows(url, scan_id) == "allowed"


def test_without_a_gate_result_nothing_is_overridden_or_allowed(url: str, store: Any) -> None:
    scan_id = mm_scan(url, store)  # not evaluated yet
    r = override(url, store, scan_id)
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "gate none"
    assert allows(url, scan_id) == "GATE_NOT_PASSED"
    for _ in range(3):  # no configuration at all: the gate fails with CONFIG_NOT_SET
        assert work(url, store)[1] == "applied"
    r = override(url, store, scan_id)
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "gate failed"
    assert allows(url, scan_id) == "GATE_NOT_PASSED"


def test_unset_reason_categories_refuse_the_override(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]}, categories="NOT_SET")
    scan_id = gated(url, store)
    r = override(url, store, scan_id)
    assert r.status_code == 409 and r.json()["error"] == "CONFIG_NOT_SET"


def test_one_override_per_evaluation_and_a_retry_replays(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})
    scan_id = gated(url, store)
    key = str(uuid.uuid4())
    first = override(url, store, scan_id, key=key)
    again = override(url, store, scan_id, key=key)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    other = override(url, store, scan_id, reason="Другая причина продолжения работы")
    assert other.status_code == 409 and other.json()["gates"][0]["detail"] == "overridden"
    assert len(events(url)) == 1


def test_a_new_evaluation_needs_its_own_override(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})
    scan_id = gated(url, store)
    assert override(url, store, scan_id).status_code == 201
    with psycopg.connect(url) as c:
        row = c.execute(
            "SELECT integrity_report FROM geometry.scan WHERE id = %s", (scan_id,)
        ).fetchone()
    assert row is not None
    report = row[0]
    with role_conn(url) as c, c.transaction():  # the gate is evaluated again
        gate.enqueue_gate(c, scan_id=scan_id, case_id=CASE, report=report, requested_by=TECH)
    assert work(url, store)[1] == "applied"
    assert allows(url, scan_id) == "GATE_NOT_PASSED"
    assert api(url, store).get(f"/api/v1/scans/{scan_id}/quality-gate").json()["override"] is None
    assert override(url, store, scan_id).status_code == 201
    assert allows(url, scan_id) == "allowed"


def test_only_a_technician_overrides_and_never_on_an_archived_case(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})
    scan_id = gated(url, store)
    r = override(url, store, scan_id, role="clinic_admin")
    assert r.status_code == 403
    with psycopg.connect(url) as c:
        c.execute(
            """UPDATE clinical."case" SET status = 'archived', archived_by = %s,
                      archived_at = now() WHERE case_id = %s""",
            (ADMIN, CASE),
        )
    r = override(url, store, scan_id)
    assert r.status_code == 409 and r.json()["error"] == "CASE_ARCHIVED"
    assert events(url) == []


def test_an_unknown_scan_is_not_found(url: str, store: Any) -> None:
    assert override(url, store, str(uuid.uuid4())).status_code == 404
