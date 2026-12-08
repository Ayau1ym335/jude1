"""FN-CAS routes: the clinic admin opens a case (FN-CAS-01); both roles find cases and see
what each contains (FN-CAS-02).

    POST /api/v1/cases   {clinic_ref?}  -> 201 {case_id, clinic_ref, status, created_at,
                                                warnings}
    GET  /api/v1/cases?q=&include_archived=&limit=      -> the case list
    GET  /api/v1/cases/{case_id}/contents               -> case header + linked objects

Refusals: 422 FIELD_TOO_LONG (clinic_ref over 64 characters), 403 ROLE_FORBIDDEN (a
technician). A duplicate clinic_ref is a warning in ``warnings``, not a refusal.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cas import cases, contents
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


# --- FN-CAS-02 ------------------------------------------------------------------------------------

Reader = Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))]
CaseId = Annotated[str, Path(pattern=r"^J-[0-9A-HJKMNP-TV-Z]{8}$", description="Case ID")]


class CaseRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    clinic_ref: str | None
    status: Literal["active", "archived"]
    created_at: datetime
    archived_at: datetime | None


class CaseHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    clinic_ref: str | None
    status: Literal["active", "archived"]
    created_by: str
    created_by_name: str | None
    created_at: datetime
    archived_at: datetime | None
    consent_references: int = Field(description="Consent references recorded (FN-CAS-04)")
    real_patient_data_enabled: bool | Literal["NOT_SET"] = Field(
        description="Real-data gate of the active configuration (FN-CFG-08)"
    )
    config_version: int | None = Field(description="Active configuration version; null if none")


class CaseObject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal[
        "scan", "prescription", "landmark_set", "frame", "measurement_set", "design_version",
        "approval", "export",
    ]  # fmt: skip
    id: str
    version: int = Field(ge=1, description="Own version; 1 for single-version records")
    created_by: str
    created_by_name: str | None
    created_at: datetime


class CaseContents(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: CaseHeader
    objects: list[CaseObject]


@router.get("", response_model=list[CaseRow])
def list_cases(
    who: Reader,
    conn: Db,
    q: Annotated[
        str | None,
        Query(max_length=64, description="Prefix of a case ID or clinic reference"),
    ] = None,
    include_archived: Annotated[bool, Query(description="Also list archived cases")] = False,
    limit: Annotated[int, Query(ge=1, le=contents.MAX_LIMIT)] = 50,
) -> list[dict[str, Any]]:
    return contents.list_cases(conn, q=q, include_archived=include_archived, limit=limit)


@router.get(
    "/{case_id}/contents",
    response_model=CaseContents,
    responses={404: {"model": ErrorResponse, "description": "No such case"}},
)
def case_contents(case_id: CaseId, who: Reader, conn: Db) -> dict[str, Any]:
    return contents.case_contents(conn, case_id)
