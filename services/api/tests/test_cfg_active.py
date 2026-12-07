"""UT-FN-CFG-04: resolve active configuration values, the NOT_SET gate (TSK-CFG-04-A).

Completion criterion: each dependent operation with an unset key returns CONFIG_NOT_SET naming
the key. No value is ever defaulted; the configuration version comes with every value.
"""

import pytest

from jude_api.domain.cfg.active import ActiveConfig, require
from jude_api.domain.cfg.schema import NOT_SET, SECTIONS, empty_document
from jude_api.platform.errors import ApiError


def cfg(**sections: object) -> ActiveConfig:
    doc = empty_document(test_only=False)
    doc["sections"].update(sections)
    return ActiveConfig(7, doc)


def refused(c: ActiveConfig, *keys: str) -> list[str | None]:
    with pytest.raises(ApiError) as err:
        require(c, *keys)
    assert err.value.code == "CONFIG_NOT_SET"
    return [g.detail for g in err.value.gates]


@pytest.mark.parametrize("section", sorted(SECTIONS))
def test_completion_criterion_every_unset_key_refuses_naming_the_key(section: str) -> None:
    assert refused(cfg(), section) == [section]


def test_all_missing_keys_are_named_together() -> None:
    c = cfg(time_zone="Asia/Almaty")
    assert refused(c, "positive_base", "time_zone", "export_frame") == [
        "positive_base",
        "export_frame",
    ]


def test_values_come_with_the_configuration_version() -> None:
    base = {"base_point_mm": [0, 0, -10], "base_normal": [0, 0, -1], "extension_mm": 5}
    r = require(
        cfg(positive_base=base, reimport_tolerance_mm=0.0001),
        "positive_base",
        "reimport_tolerance_mm",
        "positive_base/extension_mm",
    )
    assert r.config_version == 7
    assert r["positive_base"] == base and r["positive_base/extension_mm"] == 5
    assert r["reimport_tolerance_mm"] == 0.0001


def test_a_field_path_inside_an_unset_section_is_unset() -> None:
    assert refused(cfg(), "positive_base/extension_mm") == ["positive_base/extension_mm"]


def test_no_active_version_refuses_every_key() -> None:
    none = ActiveConfig(None, None)
    assert refused(none, "time_zone", "security") == ["time_zone", "security"]


def test_false_and_zero_are_values_not_unset() -> None:  # NOT_SET is only the sentinel
    r = require(
        cfg(
            real_patient_data_enabled=False,
            display_decimals={"length_mm": 0, "angle_deg": 0, "percent": 0},
        ),
        "real_patient_data_enabled",
        "display_decimals/length_mm",
    )
    assert r["real_patient_data_enabled"] is False and r["display_decimals/length_mm"] == 0
    assert NOT_SET not in r.values.values()


def test_unknown_keys_are_programming_errors() -> None:
    for key in ("colour", "positive_base/colour"):
        with pytest.raises(KeyError):
            require(
                cfg(
                    positive_base={
                        "base_point_mm": [0, 0, 0],
                        "base_normal": [0, 0, 1],
                        "extension_mm": 0,
                    }
                ),
                key,
            )
    with pytest.raises(ValueError):
        require(cfg())
