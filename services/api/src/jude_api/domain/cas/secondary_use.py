"""FN-CAS-05 Set secondary-use permission per scan (TSK-CAS-05-B; DATA-14).

    GET /api/v1/scans/{scan_id}/secondary-use   current level + history (newest first)
    PUT /api/v1/scans/{scan_id}/secondary-use   {level, consent_version} (clinic admin)

Levels are ordered: not_permitted < internal_qa < model_development < external_sharing. A scan
starts at ``not_permitted`` (FS default) and every change appends a history row.

**Set** (``set_secondary_use``):
1. The scan exists (404) and its case is writable (409 CASE_ARCHIVED / CASE_INTEGRITY_HOLD).
2. A level above not_permitted names the case's consent reference (``consent_version``): it
   must exist (409 CONSENT_REF_MISSING) and be the current version (409 ILLEGAL_STATE: a later
   reference may have narrowed the scopes).
3. **Coverage**: a level also permits every use ranked below it (the dataset filter includes a
   scan when rank(level) >= rank(required level)), so the consent's scopes must include the
   level and every level between it and not_permitted. Otherwise 422 SCOPE_NOT_COVERED with
   one gate per missing scope.
4. The same level on the same consent version again is no change: 200, no row, no event.
   Otherwise a history row is appended and ``scan.secondary_use_changed`` emitted.

Lowering the level, down to not_permitted, needs no consent reference: it only withdraws use.

``permits(level, required)`` is the dataset filter's rule, for the tasks that select scans.
"""

from datetime import datetime
from typing import Annotated, Any, Final, Literal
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

LEVELS: Final = ("not_permitted", "internal_qa", "model_development", "external_sharing")
DEFAULT_LEVEL: Final = "not_permitted"
Level = Literal["not_permitted", "internal_qa", "model_development", "external_sharing"]


def rank(level: str) -> int:
    return LEVELS.index(level)


def permits(level: str, required: str) -> bool:
    """Dataset filter (FS): a scan at ``level`` may be used where ``required`` is needed."""
    return rank(level) >= rank(required)


def required_scopes(level: str) -> tuple[str, ...]:
    """The consent scopes a level relies on: itself and every use ranked below it."""
    return LEVELS[1 : rank(level) + 1]


def _case_of(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> str:
    row = conn.execute("SELECT case_id FROM geometry.scan WHERE id = %s FOR UPDATE",
                       (scan_id,)).fetchone()  # fmt: skip
    if row is None:
        raise ApiError("NOT_FOUND")
    return str(row[0])


def secondary_use(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute("SELECT case_id FROM geometry.scan WHERE id = %s", (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    history = [
        {"seq": r[0], "level": r[1], "consent_version": r[2], "changed_by": str(r[3]),
         "changed_at": r[4]}
        for r in conn.execute(
            """SELECT seq, level, consent_version, changed_by, changed_at
                 FROM clinical.scan_secondary_use WHERE scan_id = %s ORDER BY seq DESC""",
            (scan_id,),
        ).fetchall()
    ]  # fmt: skip
    current = history[0] if history else None
    return {"scan_id": str(scan_id), "case_id": row[0],
            "level": current["level"] if current else DEFAULT_LEVEL,
            "consent_version": current["consent_version"] if current else None,
            "history": history}  # fmt: skip


def _check_consent(
    conn: psycopg.Connection[Any], case_id: str, level: str, consent_version: int | None
) -> None:
    current = conn.execute(
        "SELECT version FROM clinical.consent_ref WHERE case_id = %s ORDER BY version DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    named = None if consent_version is None else conn.execute(
        "SELECT version, scopes FROM clinical.consent_ref WHERE case_id = %s AND version = %s",
        (case_id, consent_version),
    ).fetchone()  # fmt: skip
    if named is None:
        detail = "none" if consent_version is None else f"version {consent_version} not found"
        raise ApiError("CONSENT_REF_MISSING", gates=[Gate("CONSENT_REF_MISSING", detail=detail)])
    assert current is not None  # noqa: S101 - the named version exists
    if named[0] != current[0]:
        detail = f"consent version {named[0]} superseded by {current[0]}"
        raise ApiError("ILLEGAL_STATE", gates=[Gate("ILLEGAL_STATE", detail=detail)])
    missing = [s for s in required_scopes(level) if s not in named[1]]
    if missing:
        raise ApiError("SCOPE_NOT_COVERED",
                       gates=[Gate("SCOPE_NOT_COVERED", detail=s) for s in missing])  # fmt: skip


def set_secondary_use(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, level: str,
    consent_version: int | None, *, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    if level not in LEVELS:  # the request model allows only the four; keep the domain whole
        raise ApiError("REQUEST_INVALID")
    case_id = _case_of(conn, scan_id)
    ensure_case_writable(conn, case_id)
    if level != DEFAULT_LEVEL:
        _check_consent(conn, case_id, level, consent_version)
    else:
        consent_version = None  # withdrawing use relies on no consent
    before = secondary_use(conn, scan_id)
    if (before["level"], before["consent_version"]) == (level, consent_version):
        return before  # no change: no row, no event
    seq = len(before["history"]) + 1
    conn.execute(
        """INSERT INTO clinical.scan_secondary_use
               (scan_id, seq, case_id, level, consent_version, changed_by, changed_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (scan_id, seq, case_id, level, consent_version, who.user_id, now),
    )
    aud.append(
        conn,
        aud.AuditEvent(
            "scan.secondary_use_changed",
            who.user_id,
            who.role,
            object_type="scan",
            object_id=str(scan_id),
            case_id=case_id,
            ui_session_id=who.ui_session_id,
            summary_before={"level": before["level"],
                            "consent_version": before["consent_version"]},
            summary_after={"level": level, "consent_version": consent_version},
        ),
        now=now,
    )  # fmt: skip
    return secondary_use(conn, scan_id)


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)
ScanId = Annotated[uuid.UUID, Path()]


class SecondaryUseChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int
    level: Level
    consent_version: int | None
    changed_by: str
    changed_at: datetime


class SecondaryUse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    level: Level = Field(description="Current level; not_permitted until set")
    consent_version: int | None
    history: list[SecondaryUseChange] = Field(description="Every change, newest first")


class SecondaryUseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Level
    consent_version: int | None = Field(
        default=None, ge=1,
        description="The case's current consent reference; required above not_permitted",
    )  # fmt: skip


@router.get("/{scan_id}/secondary-use", response_model=SecondaryUse,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_secondary_use(
    scan_id: ScanId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = secondary_use(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view


@router.put(
    "/{scan_id}/secondary-use",
    response_model=SecondaryUse,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such scan"},
        409: {"model": ErrorResponse,
              "description": "CONSENT_REF_MISSING, ILLEGAL_STATE (consent superseded), "
                             "CASE_ARCHIVED, CASE_INTEGRITY_HOLD"},
        422: {"model": ErrorResponse, "description": "SCOPE_NOT_COVERED"},
    },
)  # fmt: skip
def put_secondary_use(
    scan_id: ScanId,
    body: SecondaryUseRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-05"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    return idem.run(conn, lambda: set_secondary_use(conn, who, scan_id, body.level,
                                                    body.consent_version, now=now()),
                    response_model=SecondaryUse)  # fmt: skip
