"""FN-UIX-06 Number and time formatting (TSK-UIX-06-B; NFR-09, NFR-08).

Display only: stored values are never rounded or converted (they stay float64 / UTC). The two
display settings come from the active configuration through the FN-CFG-04 resolver, so an unset
value refuses with 409 CONFIG_NOT_SET instead of falling back to a built-in precision or zone.

**Numbers** (step 1): rounded half-even to ``display_decimals.<kind>`` places, where kind is
``length_mm``, ``angle_deg`` or ``percent``. The rounding applies to the value's shortest
round-trip decimal form (Python ``repr``, which is also what JavaScript ``String(x)`` gives),
not to its exact binary expansion: 2.675 displays as 2.68 at two places, as written. That makes
the browser and the server agree digit for digit; both are tested against
``packages/contracts/fixtures/format_vectors.json``. A rounded zero is shown without a sign,
and a non-finite value is a programming error (it can never be a stored measurement).

**Times** (step 2): UTC -> the configured IANA zone for display (``YYYY-MM-DD HH:MM``, and
the zone's UTC offset), and ISO 8601 UTC with ``Z`` and full precision for exports.

``GET /api/v1/display-settings`` gives the browser the same two settings and the configuration
version they come from (any signed-in role: FN-UIX-06 has no precondition).
"""

from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
import math
from typing import Annotated, Any, Final, Literal
import zoneinfo

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.cfg.active import ActiveConfig, ActiveConfigDep, Resolved, require
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import Requester
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

Kind = Literal["length_mm", "angle_deg", "percent"]
KINDS: Final[tuple[Kind, ...]] = ("length_mm", "angle_deg", "percent")
KEYS: Final = ("display_decimals", "time_zone")


def format_number(value: float, decimals: int) -> str:
    """``value`` rounded half-even to ``decimals`` places, for display only."""
    if not math.isfinite(value):
        raise ValueError("only finite values are displayed")
    if not 0 <= decimals <= 6:  # the config/1 range of display_decimals
        raise ValueError("decimals must be 0..6")
    exact = Decimal(repr(float(value)))
    rounded = exact.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_EVEN)
    if rounded.is_zero():
        rounded = abs(rounded)  # never "-0.00"
    return f"{rounded:f}"


def _aware(at: datetime) -> datetime:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("times are stored in UTC and must carry their offset")
    return at


def format_time(at: datetime, time_zone: str) -> str:
    """Display time in the clinic's zone: ``YYYY-MM-DD HH:MM (UTC+hh:mm)``."""
    local = _aware(at).astimezone(zoneinfo.ZoneInfo(time_zone))
    offset = local.strftime("%z")
    return f"{local:%Y-%m-%d %H:%M} (UTC{offset[:3]}:{offset[3:]})"


def export_time(at: datetime) -> str:
    """ISO 8601 in UTC with ``Z`` and microseconds, as stored (exports, manifests)."""
    return _aware(at).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def display_settings(cfg: ActiveConfig) -> Resolved:
    """The display settings of the active version, or 409 CONFIG_NOT_SET naming each one."""
    return require(cfg, *KEYS)


def settings_body(resolved: Resolved) -> dict[str, Any]:
    decimals = resolved["display_decimals"]
    return {
        "config_version": resolved.config_version,
        "display_decimals": {kind: decimals[kind] for kind in KINDS},
        "time_zone": resolved["time_zone"],
    }


class DisplayDecimals(BaseModel):
    model_config = ConfigDict(extra="forbid")
    length_mm: int = Field(ge=0, le=6)
    angle_deg: int = Field(ge=0, le=6)
    percent: int = Field(ge=0, le=6)


class DisplaySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config_version: int = Field(description="Configuration version the settings come from")
    display_decimals: DisplayDecimals
    time_zone: str = Field(description="IANA time zone for displayed times (stored in UTC)")


router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)


@router.get(
    "/display-settings",
    response_model=DisplaySettings,
    responses={409: {"model": ErrorResponse, "description": "CONFIG_NOT_SET"}},
)
def get_display_settings(
    who: Annotated[Requester, Depends(ActionCheck("FN-UIX-06"))], cfg: ActiveConfigDep
) -> dict[str, Any]:
    return settings_body(display_settings(cfg))
