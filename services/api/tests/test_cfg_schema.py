"""UT-FN-CFG-01: the config/1 schema (TSK-CFG-01-B; DS-16, INV-12, DEC-029).

Completion criterion: every key starts NOT_SET; the schema contains no defaults for clinical or
production keys. Plus: a fully set document is valid, and every kind of violation is reported
with the JSON pointer CONFIG_SCHEMA needs.
"""

import copy
from typing import Any

import pytest

from jude_api.domain.cfg.schema import (
    NOT_SET,
    SCHEMA,
    SECTIONS,
    empty_document,
    problems,
    section_schema,
)

FS_SECTIONS = {  # FN-CFG-01 Input Data
    "measurement_definitions", "frame_definitions", "quality_gate", "coverage_check",
    "plausible_bbox_mm", "zone_categories", "magnitude_ranges_mm", "positive_base",
    "export_frame", "reimport_tolerance_mm", "review_checklist", "repeatability_bands",
    "reason_categories", "display_decimals", "time_zone", "second_person_config_approval",
    "security", "real_patient_data_enabled",
}  # fmt: skip


def walk(node: Any) -> list[Any]:
    out = [node]
    if isinstance(node, dict):
        for v in node.values():
            out += walk(v)
    elif isinstance(node, list):
        for v in node:
            out += walk(v)
    return out


def full() -> dict[str, Any]:
    """A synthetic, fully set test document (values are fixtures, not clinic values)."""
    doc = empty_document(test_only=True)
    doc["sections"].update({
        "measurement_definitions": [{"id": "def-test-a", "version": 1}],
        "frame_definitions": [{"id": "frame-test", "version": 2}],
        "quality_gate": {"metrics": [{"metric": "boundary_edges", "threshold": 0, "action": "warn"},
                                     {"metric": "components", "threshold": 1, "action": "block"}]},
        "coverage_check": {"reference_plane_rule": "test-plane", "sector_count": 8,
                           "elevation_range_deg": {"min": 0, "max": 60},
                           "azimuth_samples_per_sector": 4, "elevation_samples": 6,
                           "presence_threshold": 0.5, "action": "warn"},
        "plausible_bbox_mm": {"min": [1, 1, 1], "max": [2, 2, 2]},
        "zone_categories": [{"code": "cat_a", "name_ru": "Категория один"}],
        "magnitude_ranges_mm": [{"op_family": "zone", "min_abs_mm": 0, "max_abs_mm": 1}],
        "positive_base": {"base_point_mm": [0, 0, -1], "base_normal": [0, 0, -1],
                          "extension_mm": 0},
        "export_frame": {"definition_ref": "test-export", "axes": ["+y", "-x", "+z"],
                         "origin_offset_mm": [0, 0, 0]},
        "reimport_tolerance_mm": 0.0001,
        "review_checklist": {"version": 1, "items": [{"id": "CHK-01", "text_ru": "Пункт"}]},
        "repeatability_bands": [{"index": "IDX", "definition_id": "def-test-a",
                                 "definition_version": 1, "band": 1, "unit": "%",
                                 "source_ref": "test"}],
        "reason_categories": [{"code": "other", "name_ru": "Другое"}],
        "display_decimals": {"length_mm": 1, "angle_deg": 1, "percent": 1},
        "time_zone": "Asia/Almaty",
        "second_person_config_approval": False,
        "security": {"max_failures": 5, "window_seconds": 900, "lock_seconds": 900,
                     "idle_timeout_seconds": 1800, "last_seen_write_interval_seconds": 60},
        "real_patient_data_enabled": False,
        "privacy_records": {"decision_record_id": "DR-test", "ver22_record_id": "VER22-test"},
    })  # fmt: skip
    return doc


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_no_defaults_anywhere_and_every_key_starts_not_set() -> None:
    assert not [n for n in walk(SCHEMA) if isinstance(n, dict) and "default" in n]
    doc = empty_document(test_only=False)
    assert set(doc["sections"]) == set(SECTIONS)
    assert set(doc["sections"].values()) == {NOT_SET}
    assert problems(doc) == []


def test_every_fs_section_exists_plus_the_privacy_records() -> None:
    assert FS_SECTIONS <= set(SECTIONS)
    assert set(SECTIONS) - FS_SECTIONS == {"privacy_records"}  # FN-CFG-08's two record IDs
    for name in SECTIONS:  # every section accepts NOT_SET
        assert {"const": NOT_SET} in section_schema(name)["anyOf"]


def test_a_fully_set_document_is_valid() -> None:
    assert problems(full()) == []


# --- violations, each with its pointer ------------------------------------------------------------


def broken(path: list[Any], value: Any) -> dict[str, Any]:
    doc = full()
    node: Any = doc
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return doc


@pytest.mark.parametrize(
    ("path", "value", "pointer"),
    [
        (["sections", "reimport_tolerance_mm"], 0, "/sections/reimport_tolerance_mm"),
        (["sections", "reimport_tolerance_mm"], "0.1", "/sections/reimport_tolerance_mm"),
        (["sections", "time_zone"], 5, "/sections/time_zone"),
        (["sections", "plausible_bbox_mm", "min"], [1, 1], "/sections/plausible_bbox_mm/min"),
        (["sections", "quality_gate", "metrics", 0, "metric"], "made_up",
         "/sections/quality_gate/metrics/0/metric"),
        (["sections", "quality_gate", "metrics", 0, "action"], "stop",
         "/sections/quality_gate/metrics/0/action"),
        (["sections", "positive_base", "colour"], "red", "/sections/positive_base"),
        (["sections", "review_checklist", "items", 0, "id"], "ITEM-1",
         "/sections/review_checklist/items/0/id"),
        (["sections", "display_decimals", "percent"], 9, "/sections/display_decimals/percent"),
        (["sections", "zone_categories"], [], "/sections/zone_categories"),
        (["test_only"], "yes", "/test_only"),
        (["schema"], "config/2", "/schema"),
    ],
)  # fmt: skip
def test_schema_violations_name_their_place(path: list[Any], value: Any, pointer: str) -> None:
    assert problems(broken(path, value)) == [pointer]


def test_unknown_and_missing_sections() -> None:
    doc = full()
    doc["sections"]["colour_scheme"] = "blue"
    assert problems(doc) == ["/sections"]
    doc = full()
    del doc["sections"]["security"]
    assert problems(doc) == ["/sections"]


@pytest.mark.parametrize(
    ("path", "value", "pointer"),
    [
        (["sections", "plausible_bbox_mm"], {"min": [3, 1, 1], "max": [2, 2, 2]},
         "/sections/plausible_bbox_mm/min/0"),
        (["sections", "export_frame", "axes"], ["+y", "+x", "+z"], "/sections/export_frame/axes"),
        (["sections", "export_frame", "axes"], ["+x", "+x", "+z"], "/sections/export_frame/axes"),
        (["sections", "positive_base", "base_normal"], [0, 0, 0],
         "/sections/positive_base/base_normal"),
        (["sections", "time_zone"], "Mars/Olympus", "/sections/time_zone"),
        (["sections", "zone_categories"],
         [{"code": "a", "name_ru": "Один"}, {"code": "a", "name_ru": "Два"}],
         "/sections/zone_categories/1/code"),
        (["sections", "magnitude_ranges_mm"],
         [{"op_family": "z", "min_abs_mm": 2, "max_abs_mm": 1}],
         "/sections/magnitude_ranges_mm/0/min_abs_mm"),
        (["sections", "coverage_check", "elevation_range_deg"], {"min": 60, "max": 10},
         "/sections/coverage_check/elevation_range_deg/min"),
        (["sections", "quality_gate", "metrics"],
         [{"metric": "components", "threshold": 1, "action": "warn"},
          {"metric": "components", "threshold": 2, "action": "block"}],
         "/sections/quality_gate/metrics/1/metric"),
    ],
)  # fmt: skip
def test_cross_field_rules(path: list[Any], value: Any, pointer: str) -> None:
    assert problems(broken(path, value)) == [pointer]


def test_export_axes_accept_every_proper_rotation_only() -> None:
    import itertools

    proper = 0
    for perm in itertools.permutations("xyz"):
        for signs in itertools.product("+-", repeat=3):
            axes = [s + a for s, a in zip(signs, perm, strict=True)]
            if not problems(broken(["sections", "export_frame", "axes"], axes)):
                proper += 1
    assert proper == 24  # the rotation group of the cube: no mirror is ever accepted


def test_problems_do_not_change_the_document() -> None:
    doc = full()
    before = copy.deepcopy(doc)
    problems(doc)
    assert doc == before
