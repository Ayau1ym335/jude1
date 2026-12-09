"""FN-CAS routes: the clinic admin opens a case (FN-CAS-01); both roles find cases and see
what each contains (FN-CAS-02).

    POST /api/v1/cases   {clinic_ref?}  -> 201 {case_id, clinic_ref, status, created_at,
                                                warnings}
    GET  /api/v1/cases?q=&include_archived=&limit=      -> the case list
    GET  /api/v1/cases/{case_id}/contents               -> case header + linked objects
    PUT  /api/v1/cases/{case_id}/consent-ref            -> new consent reference version
                                                           (clinic admin, FN-CAS-04)
    GET  /api/v1/cases/{case_id}/consent-ref            -> current reference + history
    POST /api/v1/cases/{case_id}/archive                -> archive the case and its objects
                                                           (clinic admin, FN-CAS-03)
    POST /api/v1/cases/{case_id}/prescriptions?file_name=&label=
         body = the file's bytes (PDF, JPEG, PNG)       -> 201 the prescription (FN-CAS-06)
    GET  /api/v1/cases/{case_id}/prescriptions          -> the case's prescriptions (metadata)

Refusals: 422 FIELD_TOO_LONG (clinic_ref over 64 characters), 403 ROLE_FORBIDDEN (a
technician). A duplicate clinic_ref is a warning in ``warnings``, not a refusal.
"""

import datetime as dt
from datetime import date, datetime
import hashlib
import tempfile
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cas import archive, cases, consent, contents, prescriptions
from jude_api.platform.authz import ActionCheck
from jude_api.platform.blb import BlobStore, blob_store
from jude_api.platform.config_safety import environment
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.idempotency import (
    IDEMPOTENT_RESPONSES,
    IdempotentRequest,
    IdempotentUpload,
)
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse
from jude_platform.blobs import SPOOL_MAX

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
    sha256: str | None = Field(
        description="SHA-256 of a scan's original file (FR-011); null otherwise"
    )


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


# --- FN-CAS-04 ------------------------------------------------------------------------------------


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(
        min_length=1,
        max_length=consent.DOCUMENT_ID_MAX,
        description="ID of the consent document kept outside Jude",
    )
    date: dt.date = Field(description="Date on the consent document (ISO date)")
    # Checked by the domain (422 INVALID_SCOPE, FN-CAS-04), not by an enum here, which would
    # answer the generic REQUEST_INVALID.
    scopes: list[str] = Field(
        description="Subset of care, internal_qa, model_development, external_sharing; "
        "care makes the case eligible for scan upload",
        json_schema_extra={"items": {"enum": list(consent.SCOPES)}, "uniqueItems": True},
    )


class ConsentVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    document_id: str
    document_date: date
    scopes: list[str]
    upload_eligible: bool = Field(description="care is among the scopes (SEC-12)")
    created_by: str
    created_at: datetime


class ConsentHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    current: ConsentVersion | None
    versions: list[ConsentVersion] = Field(description="Every version, newest first")


@router.put(
    "/{case_id}/consent-ref",
    response_model=ConsentVersion,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such case"},
        409: {"model": ErrorResponse, "description": "CASE_ARCHIVED, CASE_INTEGRITY_HOLD"},
        422: {"model": ErrorResponse, "description": "INVALID_SCOPE"},
    },
)
def set_consent_ref(
    case_id: CaseId,
    body: ConsentRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-04"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    def record() -> dict[str, Any]:
        return consent.record_consent(conn, who, case_id, document_id=body.document_id,
                                      document_date=body.date, scopes=body.scopes,
                                      now=now())  # fmt: skip

    return idem.run(conn, record, response_model=ConsentVersion)


@router.get(
    "/{case_id}/consent-ref",
    response_model=ConsentHistory,
    responses={404: {"model": ErrorResponse, "description": "No such case"}},
)
def get_consent_ref(case_id: CaseId, who: Reader, conn: Db) -> dict[str, Any]:
    return consent.consent_history(conn, case_id)


# --- FN-CAS-03 ------------------------------------------------------------------------------------


class Archived(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    status: Literal["archived"]
    archived_at: datetime


@router.post(
    "/{case_id}/archive",
    response_model=Archived,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such case"},
        409: {"model": ErrorResponse, "description": "ACTIVE_APPROVAL_IN_USE, CASE_ARCHIVED"},
    },
)
def archive_case(
    case_id: CaseId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-03"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    return idem.run(conn, lambda: archive.archive_case(conn, who, case_id, now=now()),
                    response_model=Archived)  # fmt: skip


# --- FN-CAS-06 ------------------------------------------------------------------------------------


class Prescription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    file_name: str = Field(description="As uploaded (display only)")
    sha256: str = Field(description="SHA-256 of the stored file, byte for byte")
    mime: Literal["application/pdf", "image/jpeg", "image/png"]
    size_bytes: int
    label: str | None
    attached_by: str
    attached_at: datetime


class Prescriptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    prescriptions: list[Prescription] = Field(description="Newest first")


@router.post(
    "/{case_id}/prescriptions",
    response_model=Prescription,
    status_code=201,
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such case"},
        409: {"model": ErrorResponse, "description": "CASE_ARCHIVED, CONSENT_REF_MISSING, "
              "REAL_DATA_DISABLED, CONFIG_NOT_SET"},
        413: {"model": ErrorResponse, "description": "FILE_TOO_LARGE (over 20 MiB)"},
        415: {"model": ErrorResponse, "description": "UNSUPPORTED_TYPE (not PDF, JPEG or PNG)"},
    },
)  # fmt: skip
async def attach_prescription(
    request: Request,
    case_id: CaseId,
    file_name: Annotated[
        str,
        Query(
            min_length=1,
            max_length=prescriptions.FILE_NAME_MAX,
            pattern=r"^[^/\\\x00-\x1f\x7f]+$",  # no path separators, no control characters
            description="Name of the uploaded file (display only), URL-encoded",
        ),
    ],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-06"))],
    key: IdempotentUpload,
    conn: Db,
    store: Annotated[BlobStore, Depends(blob_store)],
    env: Annotated[str, Depends(environment)],
    now: Clock,
    label: Annotated[
        str | None,
        Query(min_length=1, max_length=prescriptions.LABEL_MAX, pattern=r"^[^\x00-\x1f\x7f]+$",
              description="Optional label (display only)"),
    ] = None,
) -> Response:  # fmt: skip
    def gates() -> None:
        with conn.transaction():  # step 1 before any byte of the body is read
            prescriptions.check_gates(conn, case_id, env)

    await run_in_threadpool(gates)
    cap = prescriptions.MAX_BYTES
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > cap:
        raise ApiError("FILE_TOO_LARGE")
    with tempfile.SpooledTemporaryFile(max_size=SPOOL_MAX) as body:
        digest, size = hashlib.sha256(), 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > cap:
                raise ApiError("FILE_TOO_LARGE")
            digest.update(chunk)
            body.write(chunk)
        idem = key.bind(digest.hexdigest())

        def record() -> dict[str, Any]:
            return prescriptions.record_prescription(
                conn, who, store, case_id, body=body, size=size, file_name=file_name,
                label=label, environment=env, now=now(),
            )  # fmt: skip

        return await run_in_threadpool(idem.run, conn, record, response_model=Prescription,
                                       status_code=201)  # fmt: skip


@router.get(
    "/{case_id}/prescriptions",
    response_model=Prescriptions,
    responses={404: {"model": ErrorResponse, "description": "No such case"}},
)
def get_prescriptions(case_id: CaseId, who: Reader, conn: Db) -> dict[str, Any]:
    return {"case_id": case_id, "prescriptions": prescriptions.list_prescriptions(conn, case_id)}
