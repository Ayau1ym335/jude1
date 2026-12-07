"""FN-CFG-01 routes (TSK-CFG-01-B): the configuration draft, technician only (DEC-020).

    GET  /api/v1/config/schema                  the config/1 JSON Schema (no defaults)
    GET  /api/v1/config/draft                   the open draft, its ETag and changed sections
    POST /api/v1/config/draft                   create it (copy of the active version, or all
                                                NOT_SET); returns the open draft if one exists
    PUT  /api/v1/config/draft/sections/{name}   replace one section (If-Match: the revision)
    POST /api/v1/config/draft/publish           publish it as version n+1 (FN-CFG-02)
    GET  /api/v1/config/versions                published versions, newest first (FN-CFG-03)
    GET  /api/v1/config/versions/{version}      one version with its diff (FN-CFG-03)
    POST /api/v1/config/versions/{version}/approve
                                                second person: approve or refuse a pending
                                                controlled change (FN-CFG-03)

Refusals: 422 CONFIG_SCHEMA (one gate per JSON pointer), 422 TEST_ONLY_VALUE (a test_only draft
in production), 409 VERSION_CONFLICT, 428 IF_MATCH_REQUIRED, 404 NOT_FOUND; approval also
403 SELF_APPROVAL_FORBIDDEN and 409 NOT_PENDING.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from jude_api.domain.cfg import approve, drafts, publish
from jude_api.domain.cfg.schema import SCHEMA, SECTIONS
from jude_api.platform.authz import ActionCheck
from jude_api.platform.config_safety import environment
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest, IfMatch, etag
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

PREFIX = "/api/v1/config"
router = APIRouter(prefix=PREFIX, responses=ERROR_RESPONSES)
Technician = Annotated[Requester, Depends(ActionCheck("FN-CFG-01"))]
Approver = Annotated[Requester, Depends(ActionCheck("FN-CFG-03"))]
VersionNumber = Annotated[int, Path(ge=1, description="Configuration version number")]
Environment = Annotated[str, Depends(environment)]
SECTION_PATTERN = "^(" + "|".join(sorted(SECTIONS)) + ")$"


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_only: bool = Field(description="Mark the draft as test fixtures (refused in production)")


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str | None = Field(default=None, max_length=500, description="Optional note")


class Published(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    state: str = Field(description="active, or pending_approval (second person, FN-CFG-03)")
    diff_sha: str = Field(description="SHA-256 of the RFC 8785 JSON of the diff")
    controlled: bool
    changed_sections: list[str]
    reapproval_flagged: int = Field(description="Approvals now needing re-approval (FR-141)")


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "refuse"]
    reason: str | None = Field(
        default=None, max_length=500, description="Required to refuse; optional to approve"
    )

    @model_validator(mode="after")
    def _refusal_has_reason(self) -> "DecisionRequest":
        if self.decision == "refuse" and not (self.reason and self.reason.strip()):
            raise ValueError("a refusal needs a reason")
        return self


class Decided(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    state: Literal["active", "refused"]
    diff_sha: str | None
    reapproval_flagged: int = Field(description="Approvals now needing re-approval (FR-141)")


class VersionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    state: str = Field(description="active, superseded, pending_approval or refused")
    test_only: bool
    controlled: bool
    diff_sha: str | None
    changed_sections: list[str]
    comment: str | None
    published_by: str
    published_at: datetime
    base_version: int | None = Field(description="The version active when it was published")
    decided_by: str | None = Field(description="Second person who approved or refused it")
    decided_at: datetime | None
    decision_reason: str | None


class VersionDetail(VersionSummary):
    diff: dict[str, Any] | None = Field(description='{section: {"from": old, "to": new}}')


class SectionEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Any = Field(description='The section value, or "NOT_SET"')


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    base_version: int | None = Field(description="Active version it was copied from; null if none")
    revision: int = Field(ge=1, description="Its ETag: send it as If-Match to edit")
    document: dict[str, Any] = Field(description="The whole config/1 document")
    changed_sections: list[str] = Field(description="Sections that differ from the active version")


@router.get("/schema")
def get_schema(who: Technician) -> dict[str, Any]:
    return SCHEMA


@router.get(
    "/draft",
    response_model=Draft,
    responses={404: {"model": ErrorResponse, "description": "No open draft"}},
)
def get_draft(who: Technician, conn: Db, response: Response) -> dict[str, Any]:
    draft = drafts.get_draft(conn)
    conn.commit()
    if draft is None:
        raise ApiError("NOT_FOUND")
    response.headers["ETag"] = etag(draft["revision"])
    response.headers["Cache-Control"] = "no-store"
    return draft


@router.post("/draft", response_model=Draft, status_code=201, responses=IDEMPOTENT_RESPONSES)
def create_draft(
    body: DraftRequest, who: Technician, idem: IdempotentRequest, conn: Db, env: Environment
) -> Response:
    def create() -> dict[str, Any]:
        draft, _ = drafts.create_draft(conn, who, test_only=body.test_only, environment=env)
        return draft

    return idem.run(conn, create, response_model=Draft, status_code=201)


@router.put(
    "/draft/sections/{section}",
    response_model=Draft,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No open draft"},
        409: {"model": ErrorResponse, "description": "VERSION_CONFLICT"},
        422: {"model": ErrorResponse, "description": "CONFIG_SCHEMA, TEST_ONLY_VALUE"},
        428: {"model": ErrorResponse, "description": "IF_MATCH_REQUIRED"},
    },
)
def edit_section(
    section: Annotated[str, Path(pattern=SECTION_PATTERN)],
    body: SectionEdit,
    who: Technician,
    idem: IdempotentRequest,
    expected: IfMatch,
    conn: Db,
    env: Environment,
) -> Response:
    return idem.run(
        conn,
        lambda: drafts.edit_section(
            conn, who, section, body.value, expected_revision=expected, environment=env
        ),
        response_model=Draft,
    )


@router.post(
    "/draft/publish",
    response_model=Published,
    status_code=201,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No open draft"},
        409: {"model": ErrorResponse, "description": "VERSION_CONFLICT"},
        422: {
            "model": ErrorResponse,
            "description": "CONFIG_SCHEMA, TEST_ONLY_VALUE, PRIVACY_RECORD_REQUIRED",
        },
        428: {"model": ErrorResponse, "description": "IF_MATCH_REQUIRED"},
    },
)
def publish_draft(
    body: PublishRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-CFG-02"))],
    idem: IdempotentRequest,
    expected: IfMatch,
    conn: Db,
    env: Environment,
    now: Clock,
) -> Response:
    return idem.run(
        conn,
        lambda: publish.publish(
            conn, who, expected_revision=expected, comment=body.comment, environment=env, now=now()
        ),
        response_model=Published,
        status_code=201,
    )


_VERSION_COLUMNS = (
    "version, state, test_only, controlled, diff_sha, diff, comment, published_by, published_at,"
    " base_version, decided_by, decided_at, decision_reason"
)


def _version(row: tuple[Any, ...]) -> dict[str, Any]:
    (version, state, test_only, controlled, sha, changes, comment, published_by, published_at,
     base_version, decided_by, decided_at, reason) = row  # fmt: skip
    return {
        "version": version,
        "state": state,
        "test_only": test_only,
        "controlled": controlled,
        "diff_sha": sha,
        "diff": changes,
        "changed_sections": sorted(changes or {}),
        "comment": comment,
        "published_by": str(published_by),
        "published_at": published_at,
        "base_version": base_version,
        "decided_by": str(decided_by) if decided_by else None,
        "decided_at": decided_at,
        "decision_reason": reason,
    }


@router.get("/versions", response_model=list[VersionSummary])
def list_versions(who: Approver, conn: Db) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {_VERSION_COLUMNS} FROM governance.config_version ORDER BY version DESC"  # noqa: S608 - constant column list
    ).fetchall()
    return [{k: v for k, v in _version(tuple(r)).items() if k != "diff"} for r in rows]


@router.get(
    "/versions/{version}",
    response_model=VersionDetail,
    responses={404: {"model": ErrorResponse, "description": "No such version"}},
)
def get_version(version: VersionNumber, who: Approver, conn: Db) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT {_VERSION_COLUMNS} FROM governance.config_version WHERE version = %s",  # noqa: S608 - constant column list
        (version,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return _version(tuple(row))


@router.post(
    "/versions/{version}/approve",
    response_model=Decided,
    status_code=200,
    responses={
        **IDEMPOTENT_RESPONSES,
        403: {"model": ErrorResponse, "description": "SELF_APPROVAL_FORBIDDEN"},
        404: {"model": ErrorResponse, "description": "No such version"},
        409: {"model": ErrorResponse, "description": "NOT_PENDING, VERSION_CONFLICT"},
    },
)
def decide_version(
    version: VersionNumber,
    body: DecisionRequest,
    who: Approver,
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    approve.check_not_author(conn, who, version, now=now())
    return idem.run(
        conn,
        lambda: approve.decide(
            conn, who, version, decision=body.decision, reason=body.reason, now=now()
        ),
        response_model=Decided,
    )
