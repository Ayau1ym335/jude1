"""FN-SCN-07 Override a quality-gate warning (TSK-SCN-07-B; SAF-05, DATA-22, DATA-17, FR-014).

Allows informed continuation past a **warning** of the quality gate (FN-SCN-06) with a recorded
reason. A block cannot be overridden.

    POST /api/v1/scans/{scan_id}/gate-override {metrics, reason, category}   (technician)

In this order, with the scan row locked:
1. The case must be writable (CASE_ARCHIVED / CASE_INTEGRITY_HOLD). The scan's current gate
   must be ``warn``: ``block`` -> 409 GATE_BLOCKED; anything else (not evaluated, pending,
   failed, pass) -> 409 ILLEGAL_STATE naming the state. A warning that is already overridden
   -> 409 ILLEGAL_STATE (``overridden``).
2. ``len(trim(reason)) < 10`` -> 422 REASON_TOO_SHORT; no category -> 422 CATEGORY_REQUIRED.
   The category must be a code of the clinic's ``reason_categories`` (409 CONFIG_NOT_SET while
   unset; another code -> 422 REQUEST_INVALID ``category``). The metrics must be exactly the
   metrics that warned (the technician acknowledges each one; else 422 REQUEST_INVALID
   ``metrics``).
3. The override is stored (``geometry.gate_override``, tied to the gate evaluation), the scan's
   outcome tag becomes ``accepted_with_override`` (DATA-17), and ``scan.gate_override`` is
   emitted with the override id, the metrics, the category, the gate's configuration version and
   the tag. The reason text stays in the override row: no free text in the audit summary.

An override covers only the evaluation it was given for; a re-evaluated gate needs its own.
"""

from datetime import datetime
from typing import Annotated, Any, Final
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg.active import load_active, require
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

REASON_MIN_CHARS: Final = 10  # FN-SCN-07 step 2
REASON_MAX_CHARS: Final = 500  # the column's CHECK, like every other free-text reason
CATEGORIES: Final = "reason_categories"
TAG: Final = "accepted_with_override"


def _refuse(code: str, detail: str) -> ApiError:
    return ApiError(code, gates=[Gate(code, detail=detail)])


def override_view(row: Any) -> dict[str, Any]:
    (oid, scan_id, metrics, category, config_version, created_by, created_at) = row
    return {
        "id": str(oid),
        "scan_id": str(scan_id),
        "metrics": list(metrics),
        "category": category,
        "config_version": config_version,
        "created_by": str(created_by),
        "created_at": created_at,
        "outcome_tag": TAG,
    }


def current_override(conn: psycopg.Connection[Any], scan_id: uuid.UUID | str,
                     gate_job_id: uuid.UUID | str | None) -> dict[str, Any] | None:  # fmt: skip
    """The override of the scan's current gate evaluation, if there is one."""
    if gate_job_id is None:
        return None
    row = conn.execute(
        """SELECT id, scan_id, metrics, category, config_version, created_by, created_at
             FROM geometry.gate_override WHERE scan_id = %s AND gate_job_id = %s""",
        (scan_id, gate_job_id),
    ).fetchone()
    return None if row is None else override_view(row)


def override_warning(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, *, metrics: list[str],
    reason: str, category: str | None, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    row = conn.execute(
        "SELECT case_id, gate_job_id, gate_result FROM geometry.scan WHERE id = %s FOR UPDATE",
        (scan_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    case_id, gate_job_id, result = row
    ensure_case_writable(conn, case_id)
    # step 1: only a current warning can be overridden
    state = "none" if gate_job_id is None else (result or {}).get("overall") or (
        "failed" if result else "pending")  # fmt: skip
    if state == "block":
        raise _refuse("GATE_BLOCKED", "block")
    if state != "warn":
        raise _refuse("ILLEGAL_STATE", f"gate {state}")
    if current_override(conn, scan_id, gate_job_id) is not None:
        raise _refuse("ILLEGAL_STATE", "overridden")
    # step 2: the recorded reason
    if len(reason.strip()) < REASON_MIN_CHARS:
        raise _refuse("REASON_TOO_SHORT", "reason")
    if category is None or not category.strip():
        raise _refuse("CATEGORY_REQUIRED", "category")
    categories = require(load_active(conn), CATEGORIES)
    if category not in {c["code"] for c in categories[CATEGORIES]}:
        raise _refuse("REQUEST_INVALID", "category")
    warned = sorted(m["metric"] for m in result["per_metric"] if m["result"] == "warn")
    if sorted(set(metrics)) != warned or len(metrics) != len(warned):
        raise _refuse("REQUEST_INVALID", "metrics")
    # step 3: store, tag, audit
    oid = uuid.uuid4()
    conn.execute(
        """INSERT INTO geometry.gate_override (id, scan_id, gate_job_id, metrics, reason, category,
                                               config_version, created_by, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (oid, scan_id, gate_job_id, warned, reason.strip(), category,
         categories.config_version, who.user_id, now),
    )  # fmt: skip
    conn.execute(
        """UPDATE geometry.scan SET outcome_tag = %s, outcome_tagged_by = %s,
                  outcome_tagged_at = %s WHERE id = %s""",
        (TAG, who.user_id, now, scan_id),
    )
    aud.append(
        conn,
        aud.AuditEvent(
            "scan.gate_override", who.user_id, who.role, object_type="scan",
            object_id=str(scan_id), case_id=case_id, ui_session_id=who.ui_session_id,
            summary_before={"gate": "warn"},
            summary_after={"override_id": str(oid), "metrics": warned, "category": category,
                           "gate_config_version": result.get("config_version"),
                           "categories_config_version": categories.config_version,
                           "outcome_tag": TAG},
        ),
        now=now,
    )  # fmt: skip
    override = current_override(conn, scan_id, gate_job_id)
    assert override is not None  # noqa: S101 - just inserted
    return override


# --- route ---------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)


class OverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metrics: list[str] = Field(min_length=1, max_length=16,
                               description="Every metric that warned, acknowledged")  # fmt: skip
    reason: str = Field(max_length=REASON_MAX_CHARS,
                        description="Why the work continues: at least 10 characters")  # fmt: skip
    category: str | None = Field(
        default=None, max_length=32, description="A code of the clinic's reason categories"
    )


class Override(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    scan_id: str
    metrics: list[str]
    category: str
    config_version: int = Field(description="Version of the reason categories used")
    created_by: str
    created_at: datetime
    outcome_tag: str = Field(description="accepted_with_override (DATA-17)")


@router.post(
    "/{scan_id}/gate-override",
    response_model=Override,
    status_code=201,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such scan"},
        409: {"model": ErrorResponse, "description": "GATE_BLOCKED, ILLEGAL_STATE (not a "
              "current warning, or already overridden), CONFIG_NOT_SET, CASE_ARCHIVED"},
        422: {"model": ErrorResponse, "description": "REASON_TOO_SHORT, CATEGORY_REQUIRED, "
              "REQUEST_INVALID (category, metrics)"},
    },
)  # fmt: skip
def post_override(
    scan_id: Annotated[uuid.UUID, Path()],
    body: OverrideRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-07"))],
    may_access: CaseAccessCheck,
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    owner = conn.execute("SELECT case_id FROM geometry.scan WHERE id = %s", (scan_id,)).fetchone()
    if owner is None:
        raise ApiError("NOT_FOUND")
    if not may_access(who, str(owner[0])):
        raise ApiError("ROLE_FORBIDDEN")
    return idem.run(
        conn,
        lambda: override_warning(
            conn,
            who,
            scan_id,
            metrics=body.metrics,
            reason=body.reason,
            category=body.category,
            now=now(),
        ),
        response_model=Override,
        status_code=201,
    )
