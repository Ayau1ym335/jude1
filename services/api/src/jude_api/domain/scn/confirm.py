"""FN-SCN-03 Confirm scan-to-case association (TSK-SCN-03-B; FR-170, R-37).

Prevents an infant scan from being used in the wrong case.

    GET  /api/v1/scans/{scan_id}/case-confirmation   what the technician checks
    POST /api/v1/scans/{scan_id}/confirm-case {confirm: true}

1. **Show** (GET): the case ID and clinic reference, the uploaded file's name and time, the
   scan's status, and the parsed mesh's SHA-256 for the thumbnail (its display LOD, FN-UIX-02);
   plus who confirmed it and when, if anyone has. Technician or clinic admin (case contents).
2. **Confirm** (POST, technician): the scan must be ``parsed`` (else 409 ILLEGAL_STATE with the
   status) and its case writable (409 CASE_ARCHIVED / CASE_INTEGRITY_HOLD). It sets
   case_confirmed_by / at and emits ``scan.case_confirmed``. Confirming an already confirmed
   scan answers 200 with the existing confirmation and no second event (FS: idempotent).
3. **Gate** (``ensure_case_confirmed``): every downstream step on a scan (landmarks, frames,
   measurement, design: FN-ANA-01 and later) calls it first; an unconfirmed scan is 409
   CASE_ASSOC_NOT_CONFIRMED.

The confirmation is a statement by the technician; the software cannot check identity itself.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from pydantic import BaseModel, ConfigDict, Field

from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

_VIEW = """
    SELECT s.id, s.case_id, c.clinic_ref, s.file_name, s.uploaded_at, s.status, s.import_sha,
           s.case_confirmed_by, s.case_confirmed_at
      FROM geometry.scan s JOIN clinical."case" c ON c.case_id = s.case_id
     WHERE s.id = %s
"""


def _row(conn: psycopg.Connection[Any], scan_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = conn.execute(_VIEW + (" FOR UPDATE OF s" if lock else ""), (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return row


def _view(row: Any) -> dict[str, Any]:
    return {
        "scan_id": str(row[0]),
        "case_id": row[1],
        "clinic_ref": row[2],
        "file_name": row[3],
        "uploaded_at": row[4],
        "status": row[5],
        "import_sha": row[6].strip() if row[6] else None,
        "case_confirmed": row[7] is not None,
        "case_confirmed_by": str(row[7]) if row[7] else None,
        "case_confirmed_at": row[8],
    }


def confirmation_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    return _view(_row(conn, scan_id))


def confirm_case(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, *, now: datetime
) -> dict[str, Any]:
    row = _row(conn, scan_id, lock=True)
    if row[7] is not None:
        return _view(row)  # already confirmed: idempotent, no second event
    ensure_case_writable(conn, row[1])
    if row[5] != "parsed":
        raise ApiError("ILLEGAL_STATE", gates=[Gate("ILLEGAL_STATE", detail=f"scan {row[5]}")])
    conn.execute(
        "UPDATE geometry.scan SET case_confirmed_by = %s, case_confirmed_at = %s WHERE id = %s",
        (who.user_id, now, scan_id),
    )
    aud.append(
        conn,
        aud.AuditEvent(
            "scan.case_confirmed",
            who.user_id,
            who.role,
            object_type="scan",
            object_id=str(scan_id),
            case_id=row[1],
            ui_session_id=who.ui_session_id,
            summary_before={"case_confirmed": False},
            summary_after={"case_confirmed": True},
        ),
        now=now,
    )
    return _view(_row(conn, scan_id))


def ensure_case_confirmed(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> None:
    """Downstream gate: 404 for an unknown scan, 409 CASE_ASSOC_NOT_CONFIRMED until confirmed."""
    row = conn.execute(
        "SELECT case_confirmed_at FROM geometry.scan WHERE id = %s", (scan_id,)
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    if row[0] is None:
        raise ApiError(
            "CASE_ASSOC_NOT_CONFIRMED",
            gates=[Gate("CASE_ASSOC_NOT_CONFIRMED", detail=str(scan_id))],
        )


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)
ScanId = Annotated[uuid.UUID, Path()]


class CaseConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    clinic_ref: str | None
    file_name: str
    uploaded_at: datetime
    status: str
    import_sha: str | None = Field(description="Parsed mesh, for the thumbnail (display LOD)")
    case_confirmed: bool
    case_confirmed_by: str | None
    case_confirmed_at: datetime | None


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True] = Field(description="The technician's statement: this is the case")


@router.get("/{scan_id}/case-confirmation", response_model=CaseConfirmation,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_confirmation(
    scan_id: ScanId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = confirmation_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view


@router.post(
    "/{scan_id}/confirm-case",
    response_model=CaseConfirmation,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such scan"},
        409: {"model": ErrorResponse, "description": "ILLEGAL_STATE (not parsed), CASE_ARCHIVED"},
    },
)
def post_confirm(
    scan_id: ScanId,
    body: ConfirmRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-03"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    return idem.run(conn, lambda: confirm_case(conn, who, scan_id, now=now()),
                    response_model=CaseConfirmation)  # fmt: skip
