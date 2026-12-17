"""FN-SCN-10 Tag scan outcome (TSK-SCN-10-B; DATA-17, DATA-22).

Labels each scan accepted, accepted_with_override or rescanned, for re-scan burden and future
analysis (DATA-17). A label states what happened to the scan; it is not an assessment of it.

    GET /api/v1/scans/{scan_id}/outcome    the tag, who set it and when (and, if rescanned, the
                                           reason category and the superseding scan)
    PUT /api/v1/scans/{scan_id}/outcome {tag, category?, superseding_scan_id?}   (technician)

With the scan row locked:
1. The case must be writable; the scan's gate must have a result (pass, warn or block),
   otherwise 409 ILLEGAL_STATE naming the gate's state.
2. Per tag:
   - ``accepted``: the gate passed (a warning is accepted only through its override, a block
     never): otherwise 409 ILLEGAL_STATE.
   - ``accepted_with_override``: the current warning has its FN-SCN-07 override (409
     ILLEGAL_STATE otherwise); the override sets this tag itself, so this only restores it.
   - ``rescanned``: a reason category is required (422 CATEGORY_REQUIRED) and must be a code of
     the clinic's ``reason_categories`` (409 CONFIG_NOT_SET while unset, 422 REQUEST_INVALID
     ``category`` otherwise), and a superseding scan of the same case, not this one, is linked
     (422 REQUEST_INVALID ``superseding_scan_id``).
   - Category or link given for another tag -> 422 REQUEST_INVALID.
3. The tag is stored with who and when; ``scan.outcome_tagged`` records before and after (tag,
   category, link). Setting the tag the scan already has, with the same details, changes nothing
   and emits nothing.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg.active import load_active, require
from jude_api.domain.scn.gate import gate_view
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

Tag = Literal["accepted", "accepted_with_override", "rescanned"]
CATEGORIES = "reason_categories"

_SELECT = """SELECT case_id, outcome_tag, outcome_tagged_by, outcome_tagged_at, outcome_category,
                    outcome_config_version, outcome_superseding_scan_id
               FROM geometry.scan WHERE id = %s"""


def _refuse(code: str, detail: str) -> ApiError:
    return ApiError(code, gates=[Gate(code, detail=detail)])


def _view(scan_id: uuid.UUID, row: Any) -> dict[str, Any]:
    _, tag, by, at, category, version, superseded = row
    return {"scan_id": str(scan_id), "case_id": row[0], "tag": tag,
            "tagged_by": None if by is None else str(by), "tagged_at": at,
            "category": category, "config_version": version,
            "superseding_scan_id": None if superseded is None else str(superseded)}  # fmt: skip


def _summary(view: dict[str, Any]) -> dict[str, Any]:
    return {k: view[k] for k in ("tag", "category", "superseding_scan_id")}


def outcome_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(_SELECT, (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return _view(scan_id, row)


def tag_outcome(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, *, tag: Tag,
    category: str | None, superseding_scan_id: uuid.UUID | None, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    row = conn.execute(_SELECT + " FOR UPDATE", (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    before = _view(scan_id, row)
    case_id = before["case_id"]
    ensure_case_writable(conn, case_id)
    gate = gate_view(conn, scan_id)
    if gate["state"] not in ("pass", "warn", "block"):
        raise _refuse("ILLEGAL_STATE", f"gate {gate['state']}")
    version: int | None = None
    if tag == "rescanned":
        if category is None or not category.strip():
            raise _refuse("CATEGORY_REQUIRED", "category")
        categories = require(load_active(conn), CATEGORIES)
        if category not in {c["code"] for c in categories[CATEGORIES]}:
            raise _refuse("REQUEST_INVALID", "category")
        version = categories.config_version
        other = None if superseding_scan_id is None else conn.execute(
            "SELECT case_id FROM geometry.scan WHERE id = %s",
            (superseding_scan_id,)).fetchone()  # fmt: skip
        if other is None or other[0] != case_id or superseding_scan_id == scan_id:
            raise _refuse("REQUEST_INVALID", "superseding_scan_id")
    else:
        if category is not None or superseding_scan_id is not None:
            raise _refuse("REQUEST_INVALID", "category" if category is not None
                          else "superseding_scan_id")  # fmt: skip
        if tag == "accepted" and gate["state"] != "pass":
            raise _refuse("ILLEGAL_STATE", f"gate {gate['state']}")
        if tag == "accepted_with_override" and (
            gate["state"] != "warn" or gate["override"] is None
        ):
            raise _refuse("ILLEGAL_STATE", "no override")
    after = {"tag": tag, "category": category if tag == "rescanned" else None,
             "superseding_scan_id": None if superseding_scan_id is None
             else str(superseding_scan_id)}  # fmt: skip
    if _summary(before) == after:
        return before  # the same tag again: nothing changes, no event
    conn.execute(
        """UPDATE geometry.scan SET outcome_tag = %s, outcome_tagged_by = %s,
                  outcome_tagged_at = %s, outcome_category = %s, outcome_config_version = %s,
                  outcome_superseding_scan_id = %s WHERE id = %s""",
        (tag, who.user_id, now, after["category"], version, superseding_scan_id, scan_id),
    )
    aud.append(
        conn,
        aud.AuditEvent("scan.outcome_tagged", who.user_id, who.role, object_type="scan",
                       object_id=str(scan_id), case_id=case_id, ui_session_id=who.ui_session_id,
                       summary_before=_summary(before), summary_after=after),
        now=now,
    )  # fmt: skip
    return outcome_view(conn, scan_id)


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)


class Outcome(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    tag: Tag | None
    tagged_by: str | None
    tagged_at: datetime | None
    category: str | None = Field(description="Reason category (rescanned)")
    config_version: int | None = Field(description="Version of the reason categories used")
    superseding_scan_id: str | None = Field(description="The scan that replaces this one")


class OutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tag: Tag
    category: str | None = Field(default=None, max_length=32)
    superseding_scan_id: uuid.UUID | None = None


ScanId = Annotated[uuid.UUID, Path()]


@router.get("/{scan_id}/outcome", response_model=Outcome,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_outcome(
    scan_id: ScanId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = outcome_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view


@router.put(
    "/{scan_id}/outcome",
    response_model=Outcome,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such scan"},
        409: {"model": ErrorResponse,
              "description": "ILLEGAL_STATE, CONFIG_NOT_SET, CASE_ARCHIVED"},
        422: {"model": ErrorResponse,
              "description": "CATEGORY_REQUIRED, REQUEST_INVALID (category, superseding_scan_id)"},
    },
)  # fmt: skip
def put_outcome(
    scan_id: ScanId,
    body: OutcomeRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-10"))],
    may_access: CaseAccessCheck,
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    if not may_access(who, outcome_view(conn, scan_id)["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return idem.run(
        conn,
        lambda: tag_outcome(
            conn,
            who,
            scan_id,
            tag=body.tag,
            category=body.category,
            superseding_scan_id=body.superseding_scan_id,
            now=now(),
        ),
        response_model=Outcome,
    )
