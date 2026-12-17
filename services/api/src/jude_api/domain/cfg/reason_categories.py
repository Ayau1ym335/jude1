"""The clinic's reason categories, for the screens that record a reason (TSK-SCN-10-U; DATA-22).

    GET /api/v1/reason-categories   {config_version, categories: [{code, name_ru}]}

The quality-gate override (FN-SCN-07) and the rescanned outcome tag (FN-SCN-10) need a category
from the active configuration's ``reason_categories``; the technician picks one from this list.
Resolved through FN-CFG-04: while the section is NOT_SET the answer is 409 CONFIG_NOT_SET (the
list is never invented). Read-only; technicians and clinic admins.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg.active import ActiveConfigDep, require
from jude_api.platform.authz import ActionCheck
from jude_api.platform.iam import Requester
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

KEY = "reason_categories"

router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)


class ReasonCategory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    name_ru: str


class ReasonCategories(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config_version: int = Field(description="Configuration version the list comes from")
    categories: list[ReasonCategory] = Field(description="In the configured order")


@router.get(
    "/reason-categories",
    response_model=ReasonCategories,
    responses={409: {"model": ErrorResponse, "description": "CONFIG_NOT_SET"}},
)
def get_reason_categories(
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))], cfg: ActiveConfigDep
) -> dict[str, Any]:
    resolved = require(cfg, KEY)
    return {"config_version": resolved.config_version, "categories": list(resolved[KEY])}
