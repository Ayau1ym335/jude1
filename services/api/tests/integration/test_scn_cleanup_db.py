"""IT-FN-SCN-11: recorded cleanup ops of a scan on Postgres (TSK-SCN-11-B; FR-020, FR-021,
FR-022, FR-023, DATA-16; TC-DATA-16, TC-FR-020..023).

Completion criterion: disabling all cleanup ops reproduces the scan_mm hash; re-application
yields the identical hash. Ops are replayed by the worker from scan_mm into scan_prepared; a
rejected op keeps the previous scan_prepared; a change supersedes what was built on the scan
(FN-ANA-05). Thresholds and categories are test-only configuration (FN-CFG-07); synthetic T4.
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
from jude_api.domain.scn import cleanup, gate, integrity, parse, size_check, units
from jude_api.main import create_app
from jude_api.platform import blb, completion, config_safety, deps
from jude_platform.blobs import FilesystemBlobStore
from jude_worker.jobs.executor import InlineExecutor
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000d5")
ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000d6")
CASE = "J-0000006C"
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
        **cleanup.completion_handlers(),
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


PASS = {"metrics": [rule("components", 1, "warn")]}  # the T4 sphere: 1 component
REMOVE = "cleanup.remove_faces"


def ops_url(scan_id: str) -> str:
    return f"/api/v1/scans/{scan_id}/cleanup-ops"


def add(url: str, store: Any, scan_id: str, params: Any, kind: str = REMOVE,
        role: str = "technician", env: str = "test") -> Any:  # fmt: skip
    client = api(url, store, role)
    client.app.dependency_overrides[config_safety.environment] = lambda: env  # type: ignore[attr-defined]
    return client.post(ops_url(scan_id), json={"type": kind, "params": params}, headers=idem())


def toggle(url: str, store: Any, scan_id: str, seq: int, enabled: bool) -> Any:
    return api(url, store).patch(f"{ops_url(scan_id)}/{seq}", json={"enabled": enabled},
                                 headers=idem())  # fmt: skip


def undo(url: str, store: Any, scan_id: str) -> Any:
    return api(url, store).post(f"{ops_url(scan_id)}/undo", headers=idem())


def view(url: str, store: Any, scan_id: str) -> dict[str, Any]:
    r = api(url, store, "clinic_admin").get(ops_url(scan_id))
    assert r.status_code == 200, r.text
    return dict(r.json())


def replayed(url: str, store: Any, scan_id: str) -> dict[str, Any]:
    assert work(url, store)[1] == "applied"
    return view(url, store, scan_id)


def mm_sha_of(url: str, scan_id: str) -> str:
    with psycopg.connect(url) as c:
        row = c.execute("SELECT mm_sha FROM geometry.scan WHERE id = %s", (scan_id,)).fetchone()
    assert row is not None
    return str(row[0]).strip()


def changes(url: str) -> list[dict[str, Any]]:
    with psycopg.connect(url) as c:
        rows = c.execute(
            "SELECT s.summary_after FROM audit.audit_event e JOIN audit.audit_summary s"
            " ON s.seq = e.seq WHERE e.type = 'cleanup.op_changed' ORDER BY e.seq"
        ).fetchall()
    return [dict(r[0]) for r in rows]


def test_completion_criterion_disable_all_is_scan_mm_and_reapply_is_identical(
    url: str, store: Any
) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    assert view(url, store, scan_id)["prepared_sha"] is None
    r = add(url, store, scan_id, {"face_ids": [0, 1, 2]})
    assert r.status_code == 202, r.text
    assert r.json()["replay"] == "pending" and r.json()["ops"][0]["status"] == "pending"
    first = replayed(url, store, scan_id)
    prepared = first["prepared_sha"]
    assert first["replay"] == "done" and prepared != mm_sha_of(url, scan_id)
    assert first["ops"][0]["status"] == "ok" and first["ops"][0]["params"]["face_ids"] == [0, 1, 2]
    with psycopg.connect(url) as c:
        kind = c.execute("SELECT kind, parent_shas FROM data.artifact WHERE sha256 = %s",
                         (prepared,)).fetchone()  # fmt: skip
    assert kind is not None and kind[0] == "scan_prepared"
    assert [p.strip() for p in kind[1]] == [mm_sha_of(url, scan_id)]
    assert toggle(url, store, scan_id, 1, False).status_code == 202
    off = replayed(url, store, scan_id)
    assert off["prepared_sha"] == mm_sha_of(url, scan_id)  # every op disabled: scan_mm
    assert off["ops"][0]["status"] == "skipped"
    assert toggle(url, store, scan_id, 1, True).status_code == 202
    assert replayed(url, store, scan_id)["prepared_sha"] == prepared  # identical again
    actions = [c["action"] for c in changes(url)]
    assert actions == ["added", "replayed", "disabled", "replayed", "enabled", "replayed"]


def test_ops_chain_on_each_others_output_and_undo_removes_the_last(url: str, store: Any) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    add(url, store, scan_id, {"face_ids": [0]})
    one = replayed(url, store, scan_id)["prepared_sha"]
    add(url, store, scan_id, {"face_ids": [0]})  # face 0 of op 1's output
    two = replayed(url, store, scan_id)
    assert two["prepared_sha"] not in (one, None)
    assert [o["report"]["n_faces"] for o in two["ops"]] == [
        two["ops"][0]["report"]["n_faces"],
        two["ops"][0]["report"]["n_faces"] - 1,
    ]
    r = undo(url, store, scan_id)
    assert r.status_code == 202 and r.json()["ops"][1]["undone"] is True
    back = replayed(url, store, scan_id)
    assert back["prepared_sha"] == one  # the undone op stays recorded, out of the chain
    assert [(o["seq"], o["undone"]) for o in back["ops"]] == [(1, False), (2, True)]
    assert undo(url, store, scan_id).status_code == 202
    assert replayed(url, store, scan_id)["prepared_sha"] == mm_sha_of(url, scan_id)
    none = undo(url, store, scan_id)
    assert none.status_code == 409 and none.json()["gates"][0]["detail"] == "no op to undo"


def test_an_earlier_op_cannot_change_under_a_later_op_naming_ids(url: str, store: Any) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    add(url, store, scan_id, {"face_ids": [0]})
    add(url, store, scan_id, {"face_ids": [5]})
    assert work(url, store)[1] == "superseded_result"  # the first replay: replaced
    replayed(url, store, scan_id)
    r = toggle(url, store, scan_id, 1, False)
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "op 2 names ids of its input"
    assert toggle(url, store, scan_id, 2, False).status_code == 202  # the last op: fine
    assert toggle(url, store, scan_id, 1, False).status_code == 202  # now nothing later is on
    assert toggle(url, store, scan_id, 1, False).status_code == 202  # unchanged: no replay
    assert sum(1 for c in changes(url) if c["action"] == "disabled") == 2


def test_a_rejected_op_keeps_the_previous_scan_prepared(url: str, store: Any) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    add(url, store, scan_id, {"face_ids": [0]})
    good = replayed(url, store, scan_id)["prepared_sha"]
    add(url, store, scan_id, {"face_ids": [10_000_000]})  # not a face of its input
    assert work(url, store)[1] == "applied"
    after = view(url, store, scan_id)
    assert after["replay"] == "rejected" and after["reason_code"] == "PARAM_INVALID"
    assert after["prepared_sha"] == good
    assert [(o["status"], o["reason_code"]) for o in after["ops"]] == [
        ("ok", None),
        ("rejected", "PARAM_INVALID"),
    ]
    assert changes(url)[-1] == {"action": "replayed", "outcome": "rejected",
                                "reason_code": "PARAM_INVALID"}  # fmt: skip


def test_a_change_supersedes_what_was_built_on_the_scan(url: str, store: Any) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    with psycopg.connect(url) as c:
        row = c.execute(
            """INSERT INTO geometry.landmark_set (scan_id, version, reference_topology_sha,
                   frame_definition_id, frame_definition_version, created_by)
               VALUES (%s, 1, %s, 'FD-1', 1, %s) RETURNING id""",
            (scan_id, "c" * 64, TECH),
        ).fetchone()
    assert row is not None
    add(url, store, scan_id, {"face_ids": [0]})
    with psycopg.connect(url) as c:
        sup = c.execute("SELECT superseded_reason FROM geometry.landmark_set WHERE id = %s",
                        (row[0],)).fetchone()  # fmt: skip
    assert sup == ("cleanup_changed",)
    assert changes(url)[0]["superseded"]["landmark_sets"] == 1


def test_hole_fill_and_decimation_are_test_only_until_their_limits_exist(
    url: str, store: Any
) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    for kind, params in (("cleanup.fill_holes", {"loop_ids": [0]}),
                         ("cleanup.decimate", {"target_faces": 100})):  # fmt: skip
        r = add(url, store, scan_id, params, kind=kind, env="production")
        assert r.status_code == 422 and r.json()["error"] == "TEST_ONLY_VALUE", r.text
        assert r.json()["gates"][0]["detail"] == kind
    r = add(url, store, scan_id, {"target_faces": 200}, kind="cleanup.decimate")
    assert r.status_code == 202, r.text  # a test environment holds them
    assert add(url, store, scan_id, {}, kind="cleanup.nope").status_code == 422


def test_preconditions(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "warn")]})  # a warning
    parsed = parsed_scan(url, store)  # case confirmed, unit not confirmed
    r = add(url, store, parsed, {"face_ids": [0]})
    assert r.status_code == 409 and r.json()["error"] == "UNIT_NOT_CONFIRMED"
    scan_id = gated(url, store)
    r = add(url, store, scan_id, {"face_ids": [0]})
    assert r.status_code == 409 and r.json()["error"] == "GATE_NOT_PASSED"
    o = api(url, store).post(f"/api/v1/scans/{scan_id}/gate-override",
                             json={"metrics": ["components"], "reason": REASON,
                                   "category": "scan_ok_visually"}, headers=idem())  # fmt: skip
    assert o.status_code == 201
    assert add(url, store, scan_id, {"face_ids": [0]}).status_code == 202  # overridden: allowed
    assert add(url, store, scan_id, {"face_ids": [1]}, role="clinic_admin").status_code == 403
    assert add(url, store, str(uuid.uuid4()), {"face_ids": [0]}).status_code == 404
    assert toggle(url, store, scan_id, 99, False).status_code == 404


def test_a_blocked_gate_allows_no_cleanup(url: str, store: Any) -> None:
    configure(url, {"metrics": [rule("components", 0, "block")]})
    scan_id = gated(url, store)
    r = add(url, store, scan_id, {"face_ids": [0]})
    assert r.status_code == 409 and r.json()["error"] == "GATE_BLOCKED"


def test_only_the_current_replay_applies(url: str, store: Any) -> None:
    configure(url, PASS)
    scan_id = gated(url, store)
    add(url, store, scan_id, {"face_ids": [0]})
    add(url, store, scan_id, {"face_ids": [1]})  # replaces the first replay before it runs
    assert work(url, store)[1] == "superseded_result"
    done = replayed(url, store, scan_id)
    assert [o["status"] for o in done["ops"]] == ["ok", "ok"]
    assert [c["action"] for c in changes(url)] == ["added", "added", "replayed"]
