"""FN-AUD routes: the clinic admin's audit log view (FN-AUD-04) and chain check (FN-AUD-03).

    GET /api/v1/audit?case_id=&user_id=&type=&at_from=&at_to=&page=&page_size=
        -> {items: [...newest first], total, page, page_size}

    POST /api/v1/audit/verify  {from_seq?, to_seq?}  -> {ok, checked, first_broken_seq, reason,
                                                         from_seq, to_seq}   (FN-AUD-03)

Refusals: 422 INVALID_FILTER (unknown event type, a time without its UTC offset, at_from after
at_to), 403 ROLE_FORBIDDEN (a technician).
"""

from datetime import datetime
from typing import Annotated, Any
import uuid

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from jude_api.domain.aud import log_view, verify
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

router = APIRouter(prefix="/api/v1/audit", responses=ERROR_RESPONSES)


class AuditRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int
    at_utc: datetime
    type: str
    user_id: str | None
    role: str | None
    object_type: str | None
    object_id: str | None
    object_version: int | None
    case_id: str | None
    ui_session_id: str | None
    summary_before: dict[str, Any] | None
    summary_after: dict[str, Any] | None
    hash: str = Field(description="The event's link in the hash chain (ALG-58)")


class AuditPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[AuditRow] = Field(description="Newest first")
    total: int = Field(description="Events matching the filters (the CSV row count)")
    page: int
    page_size: int


@router.get(
    "",
    response_model=AuditPage,
    responses={422: {"model": ErrorResponse, "description": "INVALID_FILTER"}},
)
def audit_log(
    who: Annotated[Requester, Depends(ActionCheck("FN-AUD-04"))],
    conn: Db,
    case_id: Annotated[str | None, Query(pattern=r"^J-[0-9A-HJKMNP-TV-Z]{8}$")] = None,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
    type: Annotated[str | None, Query(max_length=64, description="Event type")] = None,
    at_from: Annotated[datetime | None, Query(description="UTC, inclusive")] = None,
    at_to: Annotated[datetime | None, Query(description="UTC, inclusive")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=log_view.MAX_PAGE_SIZE)] = 50,
) -> dict[str, Any]:
    flt = log_view.AuditFilter(case_id=case_id, user_id=user_id, type=type, at_from=at_from,
                               at_to=at_to)  # fmt: skip
    return log_view.audit_page(conn, flt, page=page, page_size=page_size)


# --- FN-AUD-03 ------------------------------------------------------------------------------------


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_seq: int | None = Field(default=None, ge=1, description="First event to check")
    to_seq: int | None = Field(default=None, ge=1, description="Last event to check")

    @model_validator(mode="after")
    def _ordered(self) -> "VerifyRequest":
        if self.from_seq and self.to_seq and self.from_seq > self.to_seq:
            raise ValueError("from_seq after to_seq")
        return self


class ChainCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    checked: int = Field(description="Events verified before the first broken link")
    first_broken_seq: int | None
    reason: str | None = Field(
        description="seq_gap, prev_hash_mismatch, hash_mismatch or head_mismatch"
    )
    from_seq: int | None
    to_seq: int | None


@router.post("/verify", response_model=ChainCheck, responses=IDEMPOTENT_RESPONSES)
def verify_chain(
    body: VerifyRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-AUD-03"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    def run() -> dict[str, Any]:
        check = verify.verify_chain(conn, from_seq=body.from_seq, to_seq=body.to_seq)
        verify.record(conn, who, check, now())
        return check.as_json()

    return idem.run(conn, run, response_model=ChainCheck)
