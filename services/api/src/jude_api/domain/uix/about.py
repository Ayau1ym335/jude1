"""FN-UIX-01 Application shell, server side (TSK-UIX-01-B; UR-09, NFR-05, SAF-01, NFR-08, STK-05).

``GET /api/v1/about`` is public, because the sign-in screen shows it before anyone has signed in.
It gives the shell what it cannot hold itself:

- **The intended-use statement (SAF-01)** exactly as approved, with its approval version ID.
  It is the manufacturer's statement for this release, not a clinic setting, so it ships as a
  versioned release file, ``intended_use.json`` next to this module (schema intended-use/1:
  version_id, text_ru, approval_ref). The approved text is the product owner's and is added
  as a reviewed change. Until it is there, the answer is ``{"status": "NOT_SET"}`` and the
  screens say the statement is not yet approved. No text is ever invented or defaulted.
- **The build version (NFR-08)** and the API contract version, for the about screen.

The same loader serves the other SAF-01 locations (report footer, export manifest) as they land.
"""

from dataclasses import dataclass
from functools import cache
import json
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter
import jsonschema
from pydantic import BaseModel, ConfigDict, Field

from jude_api.platform.schemas import ERROR_RESPONSES
from jude_platform.logs import build_version

STATEMENT_FILE: Final = Path(__file__).with_name("intended_use.json")
DISTRIBUTION: Final = "jude-api"
API_CONTRACT_VERSION: Final = "1"
STATEMENT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "version_id", "text_ru", "approval_ref"],
    "properties": {
        "schema": {"const": "intended-use/1"},
        "version_id": {"type": "string", "pattern": "^[A-Za-z0-9._-]{1,32}$"},
        "text_ru": {"type": "string", "minLength": 1, "maxLength": 4000},
        "approval_ref": {"type": "string", "minLength": 1, "maxLength": 128},
    },
}


@dataclass(frozen=True)
class IntendedUse:
    version_id: str
    text_ru: str
    approval_ref: str


class StatementFileError(RuntimeError):
    """intended_use.json exists but is not a valid intended-use/1 document."""


@cache
def intended_use(path: Path | None = None) -> IntendedUse | None:
    """The approved SAF-01 statement, or None while it has not been added to the release."""
    path = STATEMENT_FILE if path is None else path
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        jsonschema.validate(doc, STATEMENT_SCHEMA)
    except (ValueError, jsonschema.ValidationError) as exc:
        raise StatementFileError("intended_use.json is not a valid intended-use/1 file") from exc
    return IntendedUse(doc["version_id"], doc["text_ru"], doc["approval_ref"])


class Statement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(description='"approved", or "NOT_SET" until the release carries it')
    version_id: str | None = None
    text_ru: str | None = Field(default=None, description="Verbatim; never edited by the UI")
    approval_ref: str | None = None


class About(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intended_use: Statement
    build_version: str
    api_contract_version: str


def about_document(path: Path | None = None) -> dict[str, Any]:
    statement = intended_use(path)
    body: dict[str, Any] = (
        {"status": "NOT_SET"}
        if statement is None
        else {
            "status": "approved",
            "version_id": statement.version_id,
            "text_ru": statement.text_ru,
            "approval_ref": statement.approval_ref,
        }
    )
    return {
        "intended_use": body,
        "build_version": build_version(DISTRIBUTION),
        "api_contract_version": API_CONTRACT_VERSION,
    }


router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)


@router.get("/about", response_model=About)
def get_about() -> dict[str, Any]:
    return about_document()
