"""FN-SCN-08 Plausible head-size warning (job) (TSK-SCN-08-J; FR-012 second barrier; IDR-24).

A second barrier against unit errors: a scan confirmed in the wrong unit is 10, 25.4 or 1000 times
too large or too small, and its extents fall outside the configured plausible range.

1. **Queue** (``enqueue_size_check``): when the scan exists in mm (FN-SCN-04 completion), the
   ``scan.size_check.v1`` job is queued on ``scan_mm`` with the active configuration's
   ``plausible_bbox_mm`` and its version (DATA-11). While the setting is NOT_SET, the job is
   queued without it and reports ``not_configured``: a notice, not a block.
2. **Compare** (worker): extents sorted largest first against the sorted range, bounds included.
3. **Complete** (``SizeCheckCompletion``, FN-JOB-04): the outcome is stored on the scan and
   ``scan.size_checked`` emitted {outcome, extents, range when set} (FN-SCN-08 as amended
   2026-12-10). Only the scan's current check applies.

    GET /api/v1/scans/{scan_id}/size-check   the outcome, the extents and the configured range

The outcome is a warning shown with the configured range; it blocks nothing and states no
clinical meaning. The range itself is the clinic's configuration, never a value in code.
"""

from typing import Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg.active import load_active, require
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck
from jude_api.platform.completion import FinishedJob
from jude_api.platform.deps import CaseAccessCheck, Db
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester
from jude_api.platform.job import JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

SIZE_CHECK: Final = JobType("scan.size_check.v1", idempotent=True)  # deterministic
KEY: Final = "plausible_bbox_mm"


def enqueue_size_check(
    conn: psycopg.Connection[Any], *, scan_id: str, case_id: str, mm_sha: str,
    requested_by: uuid.UUID,
) -> uuid.UUID:  # fmt: skip
    """Step 1, in the caller's transaction: queue the check and make it the scan's current one."""
    params: dict[str, Any] = {"scan_id": scan_id}
    try:
        resolved = require(load_active(conn), KEY)
    except ApiError:  # CONFIG_NOT_SET: the check reports not_configured
        pass
    else:
        params |= {KEY: resolved[KEY], "config_version": resolved.config_version}
    job = enqueue(conn, SIZE_CHECK, inputs=[mm_sha], params=params, requested_by=requested_by,
                  case_id=case_id)  # fmt: skip
    conn.execute(
        "UPDATE geometry.scan SET size_check_job_id = %s, size_check = NULL WHERE id = %s",
        (job.job_id, scan_id),
    )
    return job.job_id


class SizeCheckCompletion:
    """FN-JOB-04 handler of scan.size_check.v1."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        row = conn.execute(
            "SELECT 1 FROM geometry.scan WHERE id = %s AND size_check_job_id = %s FOR UPDATE",
            (job.payload["params"]["scan_id"], job.id),
        ).fetchone()
        return row is not None

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        scan_id = job.payload["params"]["scan_id"]
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - enqueue_size_check sets it
        if job.status == "failed" or job.result is None:
            reason = job.error_code or "JOB_HANDLER_ERROR"
            result: dict[str, Any] = {"outcome": "failed", "reason_code": reason}
        else:
            report = job.result["report"]
            result = {k: report[k] for k in ("outcome", "extents_mm") if k in report}
            if "range_mm" in report:
                result["range_mm"] = report["range_mm"]
            result["config_version"] = report.get("config_version")
        conn.execute("UPDATE geometry.scan SET size_check = %s WHERE id = %s",
                     (Jsonb(result), scan_id))  # fmt: skip
        return aud.AuditEvent("scan.size_checked", job.requested_by, None, object_type="scan",
                              object_id=str(scan_id), case_id=case_id,
                              summary_after=result)  # fmt: skip


def completion_handlers() -> dict[str, Any]:
    return {SIZE_CHECK.name: SizeCheckCompletion()}


# --- read ----------------------------------------------------------------------------------------


def size_check_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute("SELECT case_id, size_check_job_id, size_check FROM geometry.scan"
                       " WHERE id = %s", (scan_id,)).fetchone()  # fmt: skip
    if row is None:
        raise ApiError("NOT_FOUND")
    case_id, job_id, check = row
    state = "none" if job_id is None else "pending" if check is None else check["outcome"]
    return {"scan_id": str(scan_id), "case_id": case_id, "state": state,
            "job_id": None if job_id is None else str(job_id),
            "extents_mm": (check or {}).get("extents_mm"),
            "range_mm": (check or {}).get("range_mm"),
            "config_version": (check or {}).get("config_version"),
            "reason_code": (check or {}).get("reason_code")}  # fmt: skip


router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)


class SizeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min: list[float]
    max: list[float]


class SizeCheckView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    state: Literal["none", "pending", "within", "outside", "not_configured", "failed"] = Field(
        description="outside: a warning shown with range_mm; not_configured: a notice; "
        "neither blocks"
    )
    job_id: str | None
    extents_mm: list[float] | None = Field(description="Bounding-box extents, largest first")
    range_mm: SizeRange | None = Field(description="The configured range, sorted the same way")
    config_version: int | None
    reason_code: str | None


@router.get("/{scan_id}/size-check", response_model=SizeCheckView,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_size_check(
    scan_id: Annotated[uuid.UUID, Path()],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = size_check_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view
