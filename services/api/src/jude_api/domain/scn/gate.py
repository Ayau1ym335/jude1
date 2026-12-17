"""FN-SCN-06 Evaluate quality gate (job) (TSK-SCN-06-J; FR-014, UR-08; DEC-029).

Blocks or warns on the scan's integrity metrics with the clinic's own thresholds. No threshold
lives in code: they are the configuration's ``quality_gate`` section (values confidential,
DEC-029), and while it is NOT_SET the gate answers CONFIG_NOT_SET, never a pass.

1. **Queue** (``enqueue_gate``): when the integrity report is stored (FN-SCN-05 completion), the
   ``scan.gate.v1`` job is queued with the report's metrics under the configuration's names
   (``gate_metrics``) and the active ``quality_gate`` with its version (DATA-11). Unset, the job
   is queued without it and the worker rejects it with CONFIG_NOT_SET, which is recorded.
2. **Evaluate** (worker, ``jude_worker.jobs.scn.evaluate_gate``): for each configured metric,
   pass if value <= threshold, else the configured action (block | warn); overall block if any
   block, warn if any warn, else pass.
3. **Complete** (``GateCompletion``, FN-JOB-04): the result is stored on the scan and
   ``scan.gate_evaluated`` emitted {overall, per-metric results, config_version}, or
   {outcome failed, reason_code}. The thresholds stay on the scan, out of the audit summary.
   Only the scan's current evaluation applies.
4. **Consequence** (``ensure_gate_allows``, called first by every step after the gate:
   landmarks FN-ANA-01, cleanup FN-SCN-11): block -> 409 GATE_BLOCKED; warn without the
   FN-SCN-07 override of this evaluation -> 409 GATE_NOT_PASSED; not evaluated, pending or
   failed (including CONFIG_NOT_SET) -> 409 GATE_NOT_PASSED. Pass, or an overridden warning,
   allows the step.

    GET /api/v1/scans/{scan_id}/quality-gate   the current result, its state and the job

**Metric values.** The configuration names a metric; the integrity report measures it. The names
are the same except ``longest_boundary_perimeter_mm``, which is the report's ``longest_loop_mm``.
A mesh without a boundary loop reports no longest loop (null); its longest boundary perimeter is
then 0 mm, which is what the gate compares (a fact of the mesh, not a chosen value).
"""

from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg.active import load_active, require
from jude_api.domain.cfg.schema import QUALITY_METRICS
from jude_api.domain.scn.override import Override, current_override
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck
from jude_api.platform.completion import FinishedJob
from jude_api.platform.deps import CaseAccessCheck, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.job import JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

GATE: Final = JobType("scan.gate.v1", idempotent=True)  # deterministic
KEY: Final = "quality_gate"
REPORT_KEY: Final = {m: m for m in QUALITY_METRICS} | {
    "longest_boundary_perimeter_mm": "longest_loop_mm"
}


def gate_metrics(report: Mapping[str, Any]) -> dict[str, float | int]:
    """The report's values under the configuration's metric names (only those it measured)."""
    out: dict[str, float | int] = {}
    for metric, key in REPORT_KEY.items():
        if key == "longest_loop_mm" and report.get(key) is None and report.get(
                "boundary_loops") == 0:  # fmt: skip
            out[metric] = 0.0  # no boundary loop: no boundary perimeter
        elif isinstance(report.get(key), int | float) and not isinstance(report.get(key), bool):
            out[metric] = report[key]
    return out


def enqueue_gate(
    conn: psycopg.Connection[Any], *, scan_id: str, case_id: str, report: Mapping[str, Any],
    requested_by: uuid.UUID,
) -> uuid.UUID:  # fmt: skip
    """Step 1, in the caller's transaction: queue the gate and make it the scan's current one."""
    params: dict[str, Any] = {"scan_id": scan_id, "metrics": gate_metrics(report)}
    try:
        resolved = require(load_active(conn), KEY)
    except ApiError:  # CONFIG_NOT_SET: the worker rejects the job with that code
        pass
    else:
        params |= {KEY: resolved[KEY], "config_version": resolved.config_version}
    job = enqueue(conn, GATE, inputs=[], params=params, requested_by=requested_by,
                  case_id=case_id)  # fmt: skip
    conn.execute("UPDATE geometry.scan SET gate_job_id = %s, gate_result = NULL WHERE id = %s",
                 (job.job_id, scan_id))  # fmt: skip
    return job.job_id


class GateCompletion:
    """FN-JOB-04 handler of scan.gate.v1."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        row = conn.execute(
            "SELECT 1 FROM geometry.scan WHERE id = %s AND gate_job_id = %s FOR UPDATE",
            (job.payload["params"]["scan_id"], job.id),
        ).fetchone()
        return row is not None

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        scan_id = job.payload["params"]["scan_id"]
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - enqueue_gate sets it
        if job.status == "failed" or job.result is None:
            reason = job.error_code or "JOB_HANDLER_ERROR"
            result: dict[str, Any] = {"outcome": "failed", "reason_code": reason}
            summary = dict(result)
        else:
            report = job.result["report"]
            result = {k: report[k] for k in ("overall", "per_metric", "config_version")}
            results = {m["metric"]: m["result"] for m in report["per_metric"]}
            summary = {"overall": report["overall"], "config_version": report["config_version"],
                       "results": results}  # fmt: skip
        conn.execute("UPDATE geometry.scan SET gate_result = %s WHERE id = %s",
                     (Jsonb(result), scan_id))  # fmt: skip
        return aud.AuditEvent("scan.gate_evaluated", job.requested_by, None, object_type="scan",
                              object_id=str(scan_id), case_id=case_id,
                              summary_after=summary)  # fmt: skip


def completion_handlers() -> dict[str, Any]:
    return {GATE.name: GateCompletion()}


# --- read ----------------------------------------------------------------------------------------


def gate_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute("SELECT case_id, gate_job_id, gate_result FROM geometry.scan WHERE id = %s",
                       (scan_id,)).fetchone()  # fmt: skip
    if row is None:
        raise ApiError("NOT_FOUND")
    case_id, job_id, result = row
    result = result or {}
    state = ("none" if job_id is None else "pending" if not result
             else result.get("overall") or "failed")  # fmt: skip
    return {"scan_id": str(scan_id), "case_id": case_id, "state": state,
            "job_id": None if job_id is None else str(job_id),
            "per_metric": result.get("per_metric"), "config_version": result.get("config_version"),
            "reason_code": result.get("reason_code"),
            "override": current_override(conn, scan_id, job_id)}  # fmt: skip


def ensure_gate_allows(conn: psycopg.Connection[Any], scan_id: uuid.UUID | str) -> None:
    """Step 4, for the steps after the gate: refuses unless it passed or its warning is
    overridden (FN-SCN-07)."""
    view = gate_view(conn, uuid.UUID(str(scan_id)))
    if view["state"] == "block":
        raise ApiError("GATE_BLOCKED", gates=[Gate("GATE_BLOCKED", detail=str(scan_id))])
    if view["state"] == "pass" or (view["state"] == "warn" and view["override"] is not None):
        return
    raise ApiError("GATE_NOT_PASSED", gates=[Gate("GATE_NOT_PASSED", detail=view["state"])])


router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)


class MetricResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str
    value: float
    threshold: float
    action: Literal["block", "warn"]
    result: Literal["pass", "block", "warn"]


class GateView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    state: Literal["none", "pending", "pass", "warn", "block", "failed"] = Field(
        description="none: no integrity report yet; failed: see reason_code (CONFIG_NOT_SET "
        "while the quality gate is not configured), never a pass"
    )
    job_id: str | None
    per_metric: list[MetricResult] | None = Field(description="Configured metrics, in order")
    config_version: int | None
    reason_code: str | None
    override: Override | None = Field(description="The FN-SCN-07 override of this warning")


@router.get("/{scan_id}/quality-gate", response_model=GateView,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_quality_gate(
    scan_id: Annotated[uuid.UUID, Path()],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = gate_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view
