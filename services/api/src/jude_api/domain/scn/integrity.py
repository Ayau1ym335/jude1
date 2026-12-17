"""FN-SCN-05 Produce integrity report (job) (TSK-SCN-05-J; FR-013, FR-171, UR-08; IDR-22).

Reports the scan's integrity metrics before landmarks or measurement are possible.

1. **Queue** (``enqueue_integrity``): when the scan exists in mm (FN-SCN-04 completion), the
   ``scan.integrity.v1`` job is queued on ``scan_mm`` with the self-intersection work budget
   ``max_pairs`` (FN-KVL-05). The budget is a deployment setting,
   ``JUDE_SELF_INTERSECTION_MAX_PAIRS``, with **no default**: unset, the job is queued without
   it and the worker refuses it with PARAM_NOT_SET, which the report records (it is never
   computed with an invented budget).
2. **Measure** (worker): FN-KVL-01..06 on the mm scan (see ``jude_worker.jobs.scn``).
3. **Complete** (``IntegrityCompletion``, FN-JOB-04): the report (metrics, kernel version) or
   the refusal code is stored on the scan, and ``scan.integrity_reported`` is emitted with
   ``outcome`` reported (and the counts) or failed (and the code), as FN-SCN-05 states
   (amended 2026-12-10). A result applies only to the scan's current integrity job.
4. **Gate**: a stored report queues the quality gate (FN-SCN-06, ``gate.enqueue_gate``) in the
   same transaction.

    GET /api/v1/scans/{scan_id}/integrity-report   the current report, its state and the job

The counts are geometry facts, not an assessment: what they mean for the case is decided by the
configured quality gate (FN-SCN-06), never here.
"""

from collections.abc import Mapping
import os
from typing import Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.scn.gate import enqueue_gate
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck
from jude_api.platform.completion import FinishedJob
from jude_api.platform.deps import CaseAccessCheck, Db
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester
from jude_api.platform.job import JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

INTEGRITY: Final = JobType("scan.integrity.v1", idempotent=True)  # deterministic
BUDGET_ENV: Final = "JUDE_SELF_INTERSECTION_MAX_PAIRS"
COUNTS: Final = ("triangles", "vertices", "boundary_loops", "non_manifold_edges",
                 "non_manifold_vertices", "isolated_vertices", "degenerate_faces", "components",
                 "self_intersecting_pairs", "inconsistent_edges")  # fmt: skip


def pair_budget(env: Mapping[str, str] = os.environ) -> int | None:
    """The deployment's self-intersection work budget, or None when it is not set."""
    raw = env.get(BUDGET_ENV, "")
    return int(raw) if raw.isdigit() and int(raw) >= 1 else None


def enqueue_integrity(
    conn: psycopg.Connection[Any], *, scan_id: str, case_id: str, mm_sha: str,
    requested_by: uuid.UUID, env: Mapping[str, str] = os.environ,
) -> uuid.UUID:  # fmt: skip
    """Step 1, in the caller's transaction: queue the report and make it the scan's current one."""
    budget = pair_budget(env)
    params: dict[str, Any] = {"scan_id": scan_id}
    if budget is not None:
        params["max_pairs"] = budget
    job = enqueue(conn, INTEGRITY, inputs=[mm_sha], params=params, requested_by=requested_by,
                  case_id=case_id)  # fmt: skip
    conn.execute(
        """UPDATE geometry.scan SET integrity_job_id = %s, integrity_report = NULL,
                  integrity_reason = NULL WHERE id = %s""",
        (job.job_id, scan_id),
    )
    return job.job_id


class IntegrityCompletion:
    """FN-JOB-04 handler of scan.integrity.v1."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        row = conn.execute(
            "SELECT 1 FROM geometry.scan WHERE id = %s AND integrity_job_id = %s FOR UPDATE",
            (job.payload["params"]["scan_id"], job.id),
        ).fetchone()
        return row is not None

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        scan_id = job.payload["params"]["scan_id"]
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - enqueue_integrity sets it

        def event(summary: dict[str, Any]) -> aud.AuditEvent:
            return aud.AuditEvent("scan.integrity_reported", job.requested_by, None,
                                  object_type="scan", object_id=str(scan_id), case_id=case_id,
                                  summary_after=summary)  # fmt: skip

        if job.status == "failed" or job.result is None:
            reason = job.error_code or "JOB_HANDLER_ERROR"
            conn.execute("UPDATE geometry.scan SET integrity_reason = %s WHERE id = %s",
                         (reason, scan_id))  # fmt: skip
            return event({"outcome": "failed", "reason_code": reason})
        report = {**job.result["report"], "kernel_version": job.result.get("kernel_version")}
        conn.execute("UPDATE geometry.scan SET integrity_report = %s WHERE id = %s",
                     (Jsonb(report), scan_id))  # fmt: skip
        enqueue_gate(conn, scan_id=str(scan_id), case_id=case_id, report=report,
                     requested_by=job.requested_by)  # fmt: skip
        return event({"outcome": "reported", **{k: report.get(k) for k in COUNTS},
                      "kernel_version": report["kernel_version"]})  # fmt: skip


def completion_handlers() -> dict[str, Any]:
    return {INTEGRITY.name: IntegrityCompletion()}


# --- read ----------------------------------------------------------------------------------------


def integrity_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(
        """SELECT s.case_id, s.integrity_job_id, s.integrity_report, s.integrity_reason,
                  j.status
             FROM geometry.scan s LEFT JOIN ops.job j ON j.id = s.integrity_job_id
            WHERE s.id = %s""",
        (scan_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    case_id, job_id, report, reason, job_status = row
    failed = reason is not None or job_status == "failed"
    state = ("none" if job_id is None else "reported" if report is not None
             else "failed" if failed else "pending")  # fmt: skip
    return {"scan_id": str(scan_id), "case_id": case_id, "state": state,
            "job_id": None if job_id is None else str(job_id), "report": report,
            "reason_code": reason}  # fmt: skip


router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)


class IntegrityView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    state: Literal["none", "pending", "reported", "failed"] = Field(
        description="none: the scan is not in mm yet; failed: see reason_code (never zeros)"
    )
    job_id: str | None
    report: dict[str, Any] | None = Field(description="FN-SCN-05 metrics and kernel version")
    reason_code: str | None


@router.get("/{scan_id}/integrity-report", response_model=IntegrityView,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_integrity_report(
    scan_id: Annotated[uuid.UUID, Path()],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = integrity_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view
