"""UT-FN-UIX-06: number and time formatting (TSK-UIX-06-B; NFR-09, NFR-08).

Completion criterion: display decimals follow the configuration, and formatting never changes
the value it shows (the database keeps full precision: IT-FN-UIX-06). The shared vectors are
the contract with the web UI (TSK-UIX-06-U).
"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st
import pytest

from jude_api.domain.cfg.active import ActiveConfig, active_config
from jude_api.domain.cfg.schema import empty_document
from jude_api.domain.uix.formatting import (
    KINDS,
    display_settings,
    export_time,
    format_number,
    format_time,
    settings_body,
)
from jude_api.main import create_app
from jude_api.platform import deps
from jude_api.platform.errors import ApiError

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "packages/contracts/fixtures/format_vectors.json")
    .read_text(encoding="utf-8")
)  # fmt: skip
DECIMALS = {"length_mm": 1, "angle_deg": 0, "percent": 2}


def cfg(**sections: Any) -> ActiveConfig:
    doc = empty_document(test_only=False)
    doc["sections"].update(sections)
    return ActiveConfig(4, doc)


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# --- shared vectors (the contract with the browser) ----------------------------------------------


@pytest.mark.parametrize("v", VECTORS["numbers"], ids=lambda v: f"{v['value']}@{v['decimals']}")
def test_numbers_match_the_shared_vectors(v: dict[str, Any]) -> None:
    assert format_number(v["value"], v["decimals"]) == v["text"]


@pytest.mark.parametrize("v", VECTORS["times"], ids=lambda v: f"{v['utc']}@{v['time_zone']}")
def test_times_match_the_shared_vectors(v: dict[str, Any]) -> None:
    at = utc(v["utc"])
    assert format_time(at, v["time_zone"]) == v["display"]
    assert export_time(at) == v["export"]


# --- numbers -------------------------------------------------------------------------------------


@given(
    st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
    st.integers(min_value=0, max_value=6),
)
def test_rounding_is_within_half_a_display_step_and_leaves_the_value(
    value: float, decimals: int
) -> None:
    before = value.hex()
    text = format_number(value, decimals)
    assert value.hex() == before  # display only
    shown = Decimal(text)
    assert shown.as_tuple().exponent == -decimals  # exactly the configured places
    assert abs(shown - Decimal(repr(value))) <= Decimal(5).scaleb(-decimals - 1)
    assert not text.startswith("-") or shown != 0  # no "-0.00"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_values_are_refused(bad: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        format_number(bad, 2)


@pytest.mark.parametrize("decimals", [-1, 7])
def test_decimals_outside_the_config_range_are_refused(decimals: int) -> None:
    with pytest.raises(ValueError, match=r"0..6"):
        format_number(1.0, decimals)


# --- times ---------------------------------------------------------------------------------------


def test_naive_times_are_refused() -> None:
    naive = datetime(2026, 12, 7, 9, 5)  # naive: the case under test
    with pytest.raises(ValueError, match="offset"):
        format_time(naive, "UTC")
    with pytest.raises(ValueError, match="offset"):
        export_time(naive)


def test_a_time_with_another_offset_is_the_same_instant() -> None:
    at = datetime(2026, 12, 7, 14, 5, tzinfo=timezone(timedelta(hours=5)))
    assert export_time(at) == "2026-12-07T09:05:00.000000Z"
    assert format_time(at, "UTC") == "2026-12-07 09:05 (UTC+00:00)"
    assert at.tzinfo is not UTC  # the caller's value is untouched


# --- settings from the active configuration (FN-CFG-04) ------------------------------------------


def test_completion_criterion_display_decimals_follow_the_configuration() -> None:
    body = settings_body(display_settings(cfg(display_decimals=DECIMALS, time_zone="Asia/Almaty")))
    assert body == {"config_version": 4, "display_decimals": DECIMALS, "time_zone": "Asia/Almaty"}
    assert [format_number(2.675, body["display_decimals"][k]) for k in KINDS] == [
        "2.7",
        "3",
        "2.68",
    ]


@pytest.mark.parametrize(
    ("sections", "missing"),
    [
        ({}, ["display_decimals", "time_zone"]),
        ({"time_zone": "UTC"}, ["display_decimals"]),
        ({"display_decimals": DECIMALS}, ["time_zone"]),
    ],
)
def test_unset_settings_refuse_naming_each_key(
    sections: dict[str, Any], missing: list[str]
) -> None:
    with pytest.raises(ApiError) as err:
        display_settings(cfg(**sections))
    assert err.value.code == "CONFIG_NOT_SET"
    assert [g.detail for g in err.value.gates] == missing


def client(role: str, active: ActiveConfig) -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=uuid.UUID(int=6), role=role, session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[deps.db] = lambda: None  # the active version is overridden
    app.dependency_overrides[active_config] = lambda: active
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("role", ["technician", "clinic_admin"])
def test_every_signed_in_role_reads_the_display_settings(role: str) -> None:
    r = client(role, cfg(display_decimals=DECIMALS, time_zone="UTC")).get(
        "/api/v1/display-settings"
    )
    assert r.status_code == 200, r.text
    assert r.json()["display_decimals"] == DECIMALS


def test_the_route_refuses_with_config_not_set() -> None:
    r = client("technician", cfg()).get("/api/v1/display-settings")
    assert (r.status_code, r.json()["error"]) == (409, "CONFIG_NOT_SET")
    assert [g["detail"] for g in r.json()["gates"]] == ["display_decimals", "time_zone"]
