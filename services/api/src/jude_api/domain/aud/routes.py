"""FN-AUD-04 route (TSK-AUD-04-B): the clinic admin's audit log view.

    GET /api/v1/audit?case_id=&user_id=&type=&at_from=&at_to=&page=&page_size=
        -> {items: [...newest first], total, page, page_size}

Refusals: 422 INVALID_FILTER (unknown event type, a time without its UTC offset, at_from after
at_to), 403 ROLE_FORBIDDEN (a technician).
"""

from datetime import datetime
from typing import Annotated, Any
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.aud import log_view
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import Db, Requester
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
