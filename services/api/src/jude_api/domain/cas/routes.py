"""FN-CAS-01 routes (TSK-CAS-01-B): the clinic admin opens a case.

    POST /api/v1/cases   {clinic_ref?}  -> 201 {case_id, clinic_ref, status, created_at,
                                                warnings}

Refusals: 422 FIELD_TOO_LONG (clinic_ref over 64 characters), 403 ROLE_FORBIDDEN (a
technician). A duplicate clinic_ref is a warning in ``warnings``, not a refusal.
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cas import cases
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

router = APIRouter(prefix="/api/v1/cases", responses=ERROR_RESPONSES)


class CaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Length is checked by the domain (422 FIELD_TOO_LONG, FN-CAS-01), so the schema states it
    # without pydantic enforcing it (which would answer the generic REQUEST_INVALID).
    clinic_ref: str | None = Field(
        default=None,
        description="Optional clinic reference, free text; no direct identifiers (DATA-10)",
        json_schema_extra={"maxLength": cases.CLINIC_REF_MAX},
    )


class ActionWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(description="Catalogued warning code; the action went ahead")
    message_ru: str


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(pattern=r"^J-[0-9A-HJKMNP-TV-Z]{8}$")
    clinic_ref: str | None
    status: str
    created_at: datetime
    warnings: list[ActionWarning] = Field(
        description="DUPLICATE_CLINIC_REF when another active case has the same clinic_ref"
    )


@router.post(
    "",
    response_model=Case,
    status_code=201,
    responses={
        **IDEMPOTENT_RESPONSES,
        422: {"model": ErrorResponse, "description": "FIELD_TOO_LONG"},
    },
)
def create_case(
    body: CaseRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-01"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    def create() -> dict[str, Any]:
        return cases.create_case(conn, who, clinic_ref=body.clinic_ref, now=now())

    return idem.run(conn, create, response_model=Case, status_code=201)
