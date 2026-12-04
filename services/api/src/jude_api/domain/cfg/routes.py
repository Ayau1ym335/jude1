"""FN-CFG-01 routes (TSK-CFG-01-B): the configuration draft, technician only (DEC-020).

    GET  /api/v1/config/schema                  the config/1 JSON Schema (no defaults)
    GET  /api/v1/config/draft                   the open draft, its ETag and changed sections
    POST /api/v1/config/draft                   create it (copy of the active version, or all
                                                NOT_SET); returns the open draft if one exists
    PUT  /api/v1/config/draft/sections/{name}   replace one section (If-Match: the revision)
    POST /api/v1/config/draft/publish           publish it as version n+1 (FN-CFG-02)

Refusals: 422 CONFIG_SCHEMA (one gate per JSON pointer), 422 TEST_ONLY_VALUE (a test_only draft
in production), 409 VERSION_CONFLICT, 428 IF_MATCH_REQUIRED, 404 NOT_FOUND.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg import drafts, publish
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
