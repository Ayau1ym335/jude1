"""FN-SCN-11 Manage cleanup operations (TSK-SCN-11-B; FR-020, FR-021, FR-022, FR-023, DATA-16;
ALG-22, ALG-15, ALG-43 (a), ALG-53).

Non-destructive, recorded cleanup of the scan: parameterised ops applied to scan_mm in seq order
give scan_prepared. Nothing is repaired silently (ALG-22): every op is the technician's.

    GET   /api/v1/scans/{scan_id}/cleanup-ops                   the ops, scan_prepared, the replay
    POST  /api/v1/scans/{scan_id}/cleanup-ops {type, params}    append an op
    PATCH /api/v1/scans/{scan_id}/cleanup-ops/{seq} {enabled}   disable or enable an op
    POST  /api/v1/scans/{scan_id}/cleanup-ops/undo              undo the last op

**Preconditions** (every change; the scan row locked): the case is writable, the scan belongs to
its case (FN-SCN-03, CASE_ASSOC_NOT_CONFIRMED) and exists in mm (409 UNIT_NOT_CONFIRMED), and the
quality gate passed or its warning is overridden (FN-SCN-06/07: GATE_BLOCKED, GATE_NOT_PASSED).

**Ops.** ``cleanup.remove_faces`` {face_ids}: the face ids of the op's *input* (the scan_prepared
the technician selected on, FN-UIX-05 resolving the selection on that full-resolution mesh); the
removed set stays in the op (DATA-16). ``cleanup.fill_holes`` and ``cleanup.decimate`` take the
limits that IDR-25 ties to the BM-02 statistics (hole perimeter P, loop size n_max; the
decimation trigger N). Until those exist they run only in a test environment: in production they
are refused with 422 TEST_ONLY_VALUE. Params are validated by the kernel (FN-KRP-04) during the
replay; a rejected op is marked rejected and the previous scan_prepared is kept.

**Changes and their inputs.** An op's ids name faces or loops of the mesh it was given. Disabling,
enabling or undoing an op changes the input of every later op, so it is refused (409
ILLEGAL_STATE, naming the op) while a later enabled op names ids (remove_faces, fill_holes): the
technician undoes those first. Undoing the last op never changes another op's input. Undone ops
stay recorded, out of the chain.

**Effect** (same transaction): the replay ``scan.cleanup.v1`` is queued with the chain, the
dependants of the scan are superseded (FN-ANA-05, ``cleanup_changed``), and
``cleanup.op_changed`` records the change {action, seq, type, enabled}. The replay's completion
stores each op's status, the new scan_prepared (artifact kind ``scan_prepared``, or scan_mm itself
while no op is enabled) and emits ``cleanup.op_changed`` {action: replayed, outcome}.
"""

from datetime import datetime
from typing import Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.ana.supersession import propagate
from jude_api.domain.scn.confirm import ensure_case_confirmed
from jude_api.domain.scn.gate import ensure_gate_allows
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.completion import FinishedJob
from jude_api.platform.config_safety import environment
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.job import JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

CLEANUP: Final = JobType("scan.cleanup.v1", idempotent=True)  # deterministic
OutputName: Final = "scan_prepared"
OpType = Literal["cleanup.remove_faces", "cleanup.fill_holes", "cleanup.decimate"]
OP_VERSION: Final[dict[str, int]] = {  # the registered versions (FN-KRP-04)
    "cleanup.remove_faces": 1, "cleanup.fill_holes": 1, "cleanup.decimate": 1,
}  # fmt: skip
NAMES_IDS: Final = frozenset({"cleanup.remove_faces", "cleanup.fill_holes"})
TEST_ONLY_OPS: Final = frozenset({"cleanup.fill_holes", "cleanup.decimate"})  # IDR-25
TEST_ENVIRONMENT: Final = "test"


def _refuse(code: str, detail: str) -> ApiError:
    return ApiError(code, gates=[Gate(code, detail=detail)])


# --- reads ---------------------------------------------------------------------------------------


def _ops(conn: psycopg.Connection[Any], scan_id: uuid.UUID | str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT seq, type, op_version, params, enabled, undone_at, status, reason_code, report,
                  created_by, created_at
             FROM geometry.cleanup_op WHERE scan_id = %s ORDER BY seq""",
        (scan_id,),
    ).fetchall()
    return [{"seq": r[0], "type": r[1], "op_version": r[2], "params": r[3], "enabled": r[4],
             "undone": r[5] is not None, "status": r[6], "reason_code": r[7], "report": r[8],
             "created_by": str(r[9]), "created_at": r[10]} for r in rows]  # fmt: skip


def cleanup_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(
        """SELECT s.case_id, s.mm_sha, s.prepared_sha, s.cleanup_job_id, s.cleanup_reason, j.status
             FROM geometry.scan s LEFT JOIN ops.job j ON j.id = s.cleanup_job_id
            WHERE s.id = %s""",
        (scan_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    case_id, mm_sha, prepared, job_id, reason, job_status = row
    replay = ("none" if job_id is None else "pending" if job_status in ("queued", "running")
              else "rejected" if reason else "done")  # fmt: skip
    return {"scan_id": str(scan_id), "case_id": case_id,
            "scan_mm_sha": mm_sha.strip() if mm_sha else None,
            "prepared_sha": prepared.strip() if prepared else None,
            "replay": replay, "job_id": None if job_id is None else str(job_id),
            "reason_code": reason, "ops": _ops(conn, scan_id)}  # fmt: skip


# --- changes -------------------------------------------------------------------------------------


def _ready(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> tuple[str, str]:
    """The preconditions of every change; (case_id, mm_sha) with the scan row locked."""
    row = conn.execute("SELECT case_id, mm_sha FROM geometry.scan WHERE id = %s FOR UPDATE",
                       (scan_id,)).fetchone()  # fmt: skip
    if row is None:
        raise ApiError("NOT_FOUND")
    case_id, mm_sha = row
    ensure_case_writable(conn, case_id)
    ensure_case_confirmed(conn, scan_id)
    if mm_sha is None:
        raise _refuse("UNIT_NOT_CONFIRMED", str(scan_id))
    ensure_gate_allows(conn, scan_id)
    return case_id, mm_sha.strip()


def enqueue_cleanup(conn: psycopg.Connection[Any], *, scan_id: uuid.UUID, case_id: str,
                    mm_sha: str, requested_by: uuid.UUID) -> uuid.UUID:  # fmt: skip
    """Queue the replay of the scan's active ops (in seq order) and make it the current one."""
    chain = [{"seq": o["seq"], "type": o["type"], "op_version": o["op_version"],
              "params": o["params"], "enabled": o["enabled"]}
             for o in _ops(conn, scan_id) if not o["undone"]]  # fmt: skip
    job = enqueue(conn, CLEANUP, inputs=[mm_sha],
                  params={"scan_id": str(scan_id), "ops": chain},
                  requested_by=requested_by, case_id=case_id)  # fmt: skip
    conn.execute(
        "UPDATE geometry.cleanup_op SET status = 'pending', reason_code = NULL, report = NULL"
        " WHERE scan_id = %s AND undone_at IS NULL",
        (scan_id,),
    )
    conn.execute("UPDATE geometry.scan SET cleanup_job_id = %s WHERE id = %s",
                 (job.job_id, scan_id))  # fmt: skip
    return job.job_id


def _changed(conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, case_id: str,
             mm_sha: str, summary: dict[str, Any], now: datetime) -> dict[str, Any]:  # fmt: skip
    enqueue_cleanup(conn, scan_id=scan_id, case_id=case_id, mm_sha=mm_sha,
                    requested_by=who.user_id)  # fmt: skip
    superseded = propagate(conn, who, "scan", scan_id, case_id=case_id, now=now)  # FN-ANA-05
    aud.append(conn, aud.AuditEvent(
        "cleanup.op_changed", who.user_id, who.role, object_type="scan", object_id=str(scan_id),
        case_id=case_id, ui_session_id=who.ui_session_id,
        summary_after={**summary, "superseded": superseded.counts()}), now=now)  # fmt: skip
    return cleanup_view(conn, scan_id)


def add_op(conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, *, type: str,
           params: dict[str, Any], env: str, now: datetime) -> dict[str, Any]:  # fmt: skip
    case_id, mm_sha = _ready(conn, scan_id)
    if type in TEST_ONLY_OPS and env != TEST_ENVIRONMENT:
        raise _refuse("TEST_ONLY_VALUE", type)  # IDR-25: limits pending BM-02
    row = conn.execute("SELECT coalesce(max(seq), 0) + 1 FROM geometry.cleanup_op"
                       " WHERE scan_id = %s", (scan_id,)).fetchone()  # fmt: skip
    assert row is not None  # noqa: S101 - an aggregate always returns a row
    seq = int(row[0])
    conn.execute(
        """INSERT INTO geometry.cleanup_op (scan_id, seq, type, op_version, params, enabled,
                                            status, created_by, created_at)
           VALUES (%s, %s, %s, %s, %s, true, 'pending', %s, %s)""",
        (scan_id, seq, type, OP_VERSION[type], Jsonb(params), who.user_id, now),
    )
    return _changed(conn, who, scan_id, case_id, mm_sha,
                    {"action": "added", "seq": seq, "type": type}, now)  # fmt: skip


def _later_naming_ids(ops: list[dict[str, Any]], seq: int) -> list[dict[str, Any]]:
    return [o for o in ops if o["seq"] > seq and not o["undone"] and o["enabled"]
            and o["type"] in NAMES_IDS]  # fmt: skip


def set_enabled(conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, seq: int, *,
                enabled: bool, now: datetime) -> dict[str, Any]:  # fmt: skip
    case_id, mm_sha = _ready(conn, scan_id)
    ops = _ops(conn, scan_id)
    target = next((o for o in ops if o["seq"] == seq and not o["undone"]), None)
    if target is None:
        raise ApiError("NOT_FOUND")
    if target["enabled"] == enabled:
        return cleanup_view(conn, scan_id)  # nothing changes: no replay, no event
    blocking = _later_naming_ids(ops, seq)
    if blocking:
        raise _refuse("ILLEGAL_STATE", f"op {blocking[0]['seq']} names ids of its input")
    conn.execute("UPDATE geometry.cleanup_op SET enabled = %s WHERE scan_id = %s AND seq = %s",
                 (enabled, scan_id, seq))  # fmt: skip
    return _changed(conn, who, scan_id, case_id, mm_sha,
                    {"action": "enabled" if enabled else "disabled", "seq": seq,
                     "type": target["type"]}, now)  # fmt: skip


def undo_last(conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, *,
              now: datetime) -> dict[str, Any]:  # fmt: skip
    case_id, mm_sha = _ready(conn, scan_id)
    active = [o for o in _ops(conn, scan_id) if not o["undone"]]
    if not active:
        raise _refuse("ILLEGAL_STATE", "no op to undo")
    last = active[-1]
    conn.execute(
        "UPDATE geometry.cleanup_op SET undone_by = %s, undone_at = %s, status = 'skipped'"
        " WHERE scan_id = %s AND seq = %s",
        (who.user_id, now, scan_id, last["seq"]),
    )
    summary = {"action": "undone", "seq": last["seq"], "type": last["type"]}
    return _changed(conn, who, scan_id, case_id, mm_sha, summary, now)


# --- completion ----------------------------------------------------------------------------------


class CleanupCompletion:
    """FN-JOB-04 handler of scan.cleanup.v1."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        row = conn.execute(
            "SELECT 1 FROM geometry.scan WHERE id = %s AND cleanup_job_id = %s FOR UPDATE",
            (job.payload["params"]["scan_id"], job.id),
        ).fetchone()
        return row is not None

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        scan_id = job.payload["params"]["scan_id"]
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - enqueue_cleanup sets it
        (mm_sha,) = job.payload["inputs"]
        result = job.result or {}
        steps = (result.get("report") or {}).get("steps", [])
        for step in steps:
            conn.execute(
                """UPDATE geometry.cleanup_op SET status = %s, reason_code = %s, report = %s
                    WHERE scan_id = %s AND seq = %s AND undone_at IS NULL""",
                (step["status"], step.get("reason_code"),
                 Jsonb({k: v for k, v in step.items() if k not in ("seq", "type", "op_version",
                                                                   "status", "reason_code")}),
                 scan_id, step["seq"]),
            )  # fmt: skip
        if job.status == "failed":
            reason = job.error_code or "JOB_HANDLER_ERROR"
            if not steps:  # nothing ran: every pending op takes the job's outcome
                conn.execute(
                    "UPDATE geometry.cleanup_op SET status = 'failed', reason_code = %s"
                    " WHERE scan_id = %s AND undone_at IS NULL AND status = 'pending'",
                    (reason, scan_id),
                )
            conn.execute("UPDATE geometry.scan SET cleanup_reason = %s WHERE id = %s",
                         (reason, scan_id))  # fmt: skip
            summary: dict[str, Any] = {"action": "replayed", "outcome": "rejected",
                                       "reason_code": reason}  # fmt: skip
        else:
            blob = (result.get("output_blobs") or {}).get(OutputName)
            prepared = mm_sha if blob is None else blob["sha256"]
            if blob is not None:
                conn.execute(
                    """INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units,
                                                  stats, lib_versions, display_only, bucket,
                                                  size_bytes)
                       VALUES (%s, %s, 'scan_prepared', %s, 'F_scan', 'mm', %s, %s, false,
                               'artifacts', %s)
                       ON CONFLICT (case_id, sha256) DO NOTHING""",
                    (case_id, prepared, [mm_sha], Jsonb(result["report"].get("prepared", {})),
                     Jsonb(result.get("lib_versions", {})), blob["size_bytes"]),
                )  # fmt: skip
            conn.execute("UPDATE geometry.scan SET prepared_sha = %s, cleanup_reason = NULL"
                         " WHERE id = %s", (prepared, scan_id))  # fmt: skip
            summary = {"action": "replayed", "outcome": "ok", "prepared_sha": prepared,
                       "ops": len(steps)}  # fmt: skip
        return aud.AuditEvent("cleanup.op_changed", job.requested_by, None, object_type="scan",
                              object_id=str(scan_id), case_id=case_id,
                              summary_after=summary)  # fmt: skip


def completion_handlers() -> dict[str, Any]:
    return {CLEANUP.name: CleanupCompletion()}


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)
ScanId = Annotated[uuid.UUID, Path()]
Technician = Annotated[Requester, Depends(ActionCheck("FN-SCN-11"))]
Environment = Annotated[str, Depends(environment)]


class CleanupOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int
    type: str
    op_version: int
    params: dict[str, Any]
    enabled: bool
    undone: bool = Field(description="Undone ops stay recorded and are out of the chain")
    status: str = Field(description="pending, ok, skipped, rejected, failed or not_run")
    reason_code: str | None
    report: dict[str, Any] | None
    created_by: str
    created_at: datetime


class CleanupView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    scan_mm_sha: str | None
    prepared_sha: str | None = Field(description="scan_prepared (scan_mm while no op is enabled)")
    replay: Literal["none", "pending", "done", "rejected"]
    job_id: str | None
    reason_code: str | None = Field(description="Why the last replay stopped (previous kept)")
    ops: list[CleanupOp]


class AddOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: OpType
    params: dict[str, Any] = Field(description="The op's params; validated by the kernel")


class SetEnabled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


CHANGE_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    **IDEMPOTENT_RESPONSES,
    404: {"model": ErrorResponse, "description": "No such scan or op"},
    409: {"model": ErrorResponse, "description": "UNIT_NOT_CONFIRMED, GATE_NOT_PASSED, "
          "GATE_BLOCKED, CASE_ASSOC_NOT_CONFIRMED, ILLEGAL_STATE, CASE_ARCHIVED"},
    422: {"model": ErrorResponse, "description": "TEST_ONLY_VALUE (IDR-25), REQUEST_INVALID"},
}  # fmt: skip


def _access(conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID,
            may_access: Any) -> None:  # fmt: skip
    row = conn.execute("SELECT case_id FROM geometry.scan WHERE id = %s", (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    if not may_access(who, str(row[0])):
        raise ApiError("ROLE_FORBIDDEN")


@router.get("/{scan_id}/cleanup-ops", response_model=CleanupView,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_cleanup(
    scan_id: ScanId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    _access(conn, who, scan_id, may_access)
    return cleanup_view(conn, scan_id)


@router.post("/{scan_id}/cleanup-ops", response_model=CleanupView, status_code=202,
             responses=CHANGE_RESPONSES)  # fmt: skip
def post_op(
    scan_id: ScanId,
    body: AddOp,
    who: Technician,
    may_access: CaseAccessCheck,
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
    env: Environment,
) -> Response:
    _access(conn, who, scan_id, may_access)
    return idem.run(conn, lambda: add_op(conn, who, scan_id, type=body.type, params=body.params,
                                         env=env, now=now()),
                    response_model=CleanupView, status_code=202)  # fmt: skip


@router.patch("/{scan_id}/cleanup-ops/{seq}", response_model=CleanupView, status_code=202,
              responses=CHANGE_RESPONSES)  # fmt: skip
def patch_op(scan_id: ScanId, seq: Annotated[int, Path(ge=1)], body: SetEnabled, who: Technician,
             may_access: CaseAccessCheck, idem: IdempotentRequest, conn: Db,
             now: Clock) -> Response:  # fmt: skip
    _access(conn, who, scan_id, may_access)
    return idem.run(conn, lambda: set_enabled(conn, who, scan_id, seq, enabled=body.enabled,
                                              now=now()),
                    response_model=CleanupView, status_code=202)  # fmt: skip


@router.post("/{scan_id}/cleanup-ops/undo", response_model=CleanupView, status_code=202,
             responses=CHANGE_RESPONSES)  # fmt: skip
def post_undo(scan_id: ScanId, who: Technician, may_access: CaseAccessCheck,
              idem: IdempotentRequest, conn: Db, now: Clock) -> Response:  # fmt: skip
    _access(conn, who, scan_id, may_access)
    return idem.run(conn, lambda: undo_last(conn, who, scan_id, now=now()),
                    response_model=CleanupView, status_code=202)  # fmt: skip
