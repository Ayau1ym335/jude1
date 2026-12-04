"""The configuration document config/1 (DS-16, IF-07; FN-CFG-01; INV-12, DEC-029).

**NOT_SET semantics.** Every section value is either the string ``"NOT_SET"`` or a value of
its exact type. The schema has **no** ``default`` keyword anywhere, and the empty document
(``empty_document``) has every section NOT_SET: nothing ships with a production value. A
consumer that needs a NOT_SET value refuses with CONFIG_NOT_SET (FN-CFG-04).

**Section shapes.** The 18 section names come from FN-CFG-01. Where a consuming function's
specification pins a shape, that shape is used:

- ``plausible_bbox_mm`` {min[3], max[3]} (FN-SCN-08);
- ``positive_base`` {base point, unit normal, extension_mm} (FN-KOP-06);
- ``export_frame`` {origin rule, axes} (FN-KFR-04);
- ``display_decimals``, ``time_zone`` (FN-UIX-06);
- ``security`` (SD-01 / SD-02, the keys of ``security.json``);
- ``real_patient_data_enabled`` and its records (FN-CFG-08).

The other sections get the smallest shape their consumers need. This is an engineering
decision of 2026-12-04, delegated by the product owner and recorded in ERROR_CATALOGUE.md.
The schema evolves by version (config/2 with a migration function, IF-07).

Cross-field rules that JSON Schema cannot state are checked in ``semantic_problems``: unique
codes, min ≤ max, a right-handed export axis permutation, a non-zero normal, a known time zone.
Each problem is a JSON pointer, as CONFIG_SCHEMA requires.
"""

from collections.abc import Iterator
import copy
from typing import Any, Final
import zoneinfo

import jsonschema

SCHEMA_ID: Final = "config/1"
NOT_SET: Final = "NOT_SET"

_NOT_SET: Final = {"const": NOT_SET}
_CODE: Final = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,31}$"}
_TEXT: Final = {"type": "string", "minLength": 1, "maxLength": 500}
_NAME_RU: Final = {"type": "string", "minLength": 1, "maxLength": 120}
_REF: Final = {"type": "string", "minLength": 1, "maxLength": 128}
_VEC3: Final = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
_NONNEG3: Final = {
    "type": "array",
    "items": {"type": "number", "minimum": 0},
    "minItems": 3,
    "maxItems": 3,
}
_POSINT: Final = {"type": "integer", "minimum": 1}
_ACTION: Final = {"enum": ["block", "warn"]}
_SIGNED_AXES: Final = ["+x", "-x", "+y", "-y", "+z", "-z"]
# metrics of the integrity report (FN-SCN-05, FN-KVL-01…06), compared as value <= threshold
QUALITY_METRICS: Final = (
    "boundary_edges",
    "boundary_loops",
    "longest_boundary_perimeter_mm",
    "non_manifold_edges",
    "non_manifold_vertices",
    "degenerate_faces",
    "components",
    "inconsistent_edges",
    "self_intersecting_pairs",
)


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(props),
        "properties": props,
    }


def _list(item: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": item, "minItems": 1}


_DEF_REF: Final = _obj({"id": _REF, "version": _POSINT})

SECTIONS: Final[dict[str, dict[str, Any]]] = {
    # versioned definitions owned by FN-CFG-05 / FN-CFG-06; the configuration selects them
    "measurement_definitions": _list(_DEF_REF),
    "frame_definitions": _list(_DEF_REF),
    # FN-SCN-06: per metric, pass if value <= threshold, else the action
    "quality_gate": _obj(
        {
            "metrics": _list(
                _obj(
                    {
                        "metric": {"enum": list(QUALITY_METRICS)},
                        "threshold": {"type": "number", "minimum": 0},
                        "action": _ACTION,
                    }
                )
            )
        }
    ),
    # FN-KAN-03 (ALG-34): sectors above the reference plane, ray sampling, presence threshold
    "coverage_check": _obj(
        {
            "reference_plane_rule": _REF,
            "sector_count": _POSINT,
            "elevation_range_deg": _obj(
                {
                    "min": {"type": "number", "minimum": 0, "maximum": 90},
                    "max": {"type": "number", "minimum": 0, "maximum": 90},
                }
            ),
            "azimuth_samples_per_sector": _POSINT,
            "elevation_samples": _POSINT,
            "presence_threshold": {"type": "number", "minimum": 0, "maximum": 1},
            "action": _ACTION,
        }
    ),
    "plausible_bbox_mm": _obj({"min": _NONNEG3, "max": _NONNEG3}),  # FN-SCN-08
    "zone_categories": _list(_obj({"code": _CODE, "name_ru": _NAME_RU})),  # FR-054
    # FN-DES-05: |value| of an op family's magnitude is compared with [min_abs, max_abs]
    "magnitude_ranges_mm": _list(
        _obj(
            {
                "op_family": _REF,
                "min_abs_mm": {"type": "number", "minimum": 0},
                "max_abs_mm": {"type": "number", "exclusiveMinimum": 0},
            }
        )
    ),
    # FN-KOP-06: base plane (point, unit normal away from the head) and extension
    "positive_base": _obj(
        {
            "base_point_mm": _VEC3,
            "base_normal": _VEC3,
            "extension_mm": {"type": "number", "minimum": 0},
        }
    ),
    # FN-KFR-04: export axes as a signed permutation of the anatomical axes, plus an offset
    "export_frame": _obj(
        {
            "definition_ref": _REF,
            "axes": {
                "type": "array",
                "items": {"enum": _SIGNED_AXES},
                "minItems": 3,
                "maxItems": 3,
            },
            "origin_offset_mm": _VEC3,
        }
    ),
    "reimport_tolerance_mm": {"type": "number", "exclusiveMinimum": 0},  # FN-EXP-01, KIO-07
    # FN-REV-04: every item answered Yes / No / N/A, with the checklist version recorded
    "review_checklist": _obj(
        {
            "version": _POSINT,
            "items": _list(
                _obj({"id": {"type": "string", "pattern": "^CHK-[0-9]{2,3}$"}, "text_ru": _TEXT})
            ),
        }
    ),
    # FN-MEA-02 (FR-178): a band per (index, definition version), else the fixed text
    "repeatability_bands": _list(
        _obj(
            {
                "index": _REF,
                "definition_id": _REF,
                "definition_version": _POSINT,
                "band": {"type": "number", "exclusiveMinimum": 0},
                "unit": _REF,
                "source_ref": _REF,
            }
        )
    ),
    "reason_categories": _list(_obj({"code": _CODE, "name_ru": _NAME_RU})),  # SCN-07, REV-05
    # FN-UIX-06: display precision only; stored values keep full precision (NFR-09)
    "display_decimals": _obj(
        {
            k: {"type": "integer", "minimum": 0, "maximum": 6}
            for k in ("length_mm", "angle_deg", "percent")
        }
    ),
    "time_zone": {"type": "string", "minLength": 1, "maxLength": 64},
    "second_person_config_approval": {"type": "boolean"},  # FN-CFG-03
    "security": _obj(
        {
            k: _POSINT
            for k in (
                "max_failures",
                "window_seconds",
                "lock_seconds",
                "idle_timeout_seconds",
                "last_seen_write_interval_seconds",
            )
        }
    ),  # SD-01/02
    "real_patient_data_enabled": {"type": "boolean"},  # FN-CFG-08
    "privacy_records": _obj({"decision_record_id": _REF, "ver22_record_id": _REF}),
}

SCHEMA: Final[dict[str, Any]] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_ID,
    "title": "Jude configuration document (DS-16)",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "test_only", "sections"],
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "test_only": {"type": "boolean"},
        "sections": _obj({name: {"anyOf": [_NOT_SET, s]} for name, s in SECTIONS.items()}),
    },
}
_VALIDATOR: Final = jsonschema.Draft202012Validator(SCHEMA)


def empty_document(*, test_only: bool) -> dict[str, Any]:
    """Every section NOT_SET (INV-12)."""
    return {
        "schema": SCHEMA_ID,
        "test_only": test_only,
        "sections": {name: NOT_SET for name in SECTIONS},
    }


def section_schema(name: str) -> dict[str, Any]:
    return copy.deepcopy(SCHEMA["properties"]["sections"]["properties"][name])


def _pointer(path: Any) -> str:
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in path)


def schema_problems(document: Any) -> list[str]:
    """JSON pointers of the places that violate config/1, sorted."""
    pointers = set()
    for e in _VALIDATOR.iter_errors(document):
        # for anyOf, report the deepest failing place of the typed branch
        best = max(e.context or [e], key=lambda c: len(c.absolute_path))
        pointers.add(_pointer(best.absolute_path))
    return sorted(pointers)


def _dupes(items: list[Any], key: str) -> Iterator[int]:
    seen: set[Any] = set()
    for i, item in enumerate(items):
        if item[key] in seen:
            yield i
        seen.add(item[key])


def semantic_problems(document: dict[str, Any]) -> list[str]:
    """Cross-field rules JSON Schema cannot state; JSON pointers, sorted."""
    s = document["sections"]
    out: list[str] = []

    def is_set(name: str) -> bool:
        return bool(s[name] != NOT_SET)

    for name, key in (
        ("zone_categories", "code"),
        ("reason_categories", "code"),
        ("measurement_definitions", "id"),
        ("frame_definitions", "id"),
    ):
        if is_set(name):
            out += [f"/sections/{name}/{i}/{key}" for i in _dupes(s[name], key)]
    if is_set("quality_gate"):
        out += [
            f"/sections/quality_gate/metrics/{i}/metric"
            for i in _dupes(s["quality_gate"]["metrics"], "metric")
        ]
    if is_set("review_checklist"):
        out += [
            f"/sections/review_checklist/items/{i}/id"
            for i in _dupes(s["review_checklist"]["items"], "id")
        ]
    if is_set("magnitude_ranges_mm"):
        for i, r in enumerate(s["magnitude_ranges_mm"]):
            if r["min_abs_mm"] > r["max_abs_mm"]:
                out.append(f"/sections/magnitude_ranges_mm/{i}/min_abs_mm")
        out += [
            f"/sections/magnitude_ranges_mm/{i}/op_family"
            for i in _dupes(s["magnitude_ranges_mm"], "op_family")
        ]
    if is_set("plausible_bbox_mm"):
        b = s["plausible_bbox_mm"]
        out += [
            f"/sections/plausible_bbox_mm/min/{k}" for k in range(3) if b["min"][k] > b["max"][k]
        ]
    if is_set("coverage_check"):
        e = s["coverage_check"]["elevation_range_deg"]
        if e["min"] >= e["max"]:
            out.append("/sections/coverage_check/elevation_range_deg/min")
    if is_set("positive_base") and not any(s["positive_base"]["base_normal"]):
        out.append("/sections/positive_base/base_normal")
    if is_set("export_frame"):
        out += _export_axes_problems(s["export_frame"]["axes"])
    if is_set("time_zone"):
        try:
            zoneinfo.ZoneInfo(s["time_zone"])
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            out.append("/sections/time_zone")
    return sorted(set(out))


def _export_axes_problems(axes: list[str]) -> list[str]:
    """The three signed axes must be a permutation of x, y, z with determinant +1 (no mirror)."""
    letters = [a[1] for a in axes]
    if sorted(letters) != ["x", "y", "z"]:
        return ["/sections/export_frame/axes"]
    rows = [[0, 0, 0] for _ in range(3)]
    for r, a in enumerate(axes):
        rows[r]["xyz".index(a[1])] = 1 if a[0] == "+" else -1
    (r0, r1, r2) = rows
    det = (
        r0[0] * (r1[1] * r2[2] - r1[2] * r2[1])
        - r0[1] * (r1[0] * r2[2] - r1[2] * r2[0])
        + r0[2] * (r1[0] * r2[1] - r1[1] * r2[0])
    )
    return [] if det == 1 else ["/sections/export_frame/axes"]


def problems(document: Any) -> list[str]:
    """Every config/1 violation of a whole document (schema first, then cross-field rules)."""
    found = schema_problems(document)
    return found if found else semantic_problems(document)
