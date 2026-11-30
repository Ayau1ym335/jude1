"""UT-FN-KEX-02 / PT-FN-KEX-02: validate the manifest against the published schema (ALG-52).

Completion criterion: the schema is published, and a sample manifest validates.
"""

import json
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
import pytest

from jude_kernel.core import Frame, KernelContractError, MeshArrays
from jude_kernel.k01_io import stl_header, write_binary_stl
from jude_kernel.k08_replay import jcs_bytes
from jude_kernel.k09_export import (
    MANIFEST_INVALID,
    MANIFEST_SCHEMA,
    build_manifest,
    validate_manifest,
)

PUBLISHED = Path(__file__).resolve().parents[1] / "schemas" / "jude-manifest-0.1.schema.json"
MESH = MeshArrays.create(
    np.array([[0.0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]]),
    np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]]),
    frame=Frame.F_EXPORT,
)
STL = write_binary_stl(MESH, header=stl_header("0.1.0", "J-0123ABCD", 2)).data


def sample(**over: Any) -> bytes:
    """A complete synthetic manifest built by FN-KEX-01 (placeholder values, not clinical)."""
    kw: dict[str, Any] = {
        "case_id": "J-0123ABCD", "design_version_id": "v-2", "design_version_number": 2,
        "stl_name": "J-0123ABCD_v2.stl", "stl": STL,
        "frame_matrix": [1.0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        "frame_definition_ref": "export-rule/test", "config_version": 1,
        "source_scan_sha256": "a" * 64,
        "operations": [{"seq": 1, "type": "zone.relief", "op_version": 1,
                        "category": "test-category", "name": "Зона", "params": {"x_mm": 1.5},
                        "positive_surface": "outward"}],
        "template_ref": None,
        "approval": {"approval_id": "ap-1", "geometry_sha256": "b" * 64,
                     "params_sha256": "c" * 64, "approved_at_utc": "2026-12-01T09:00:00Z"},
        "reimport_check": {"passed": True, "triangle_count_equal": True,
                           "max_vertex_deviation_mm": 0.0, "tolerance_mm": 1e-4},
        "index_values": [], "software_build": "jude 0.1.0+test",
        "created_at_utc": "2026-12-01T09:05:00Z",
        "intended_use_statement": "Test statement.",
    }  # fmt: skip
    kw.update(over)
    r = build_manifest(**kw)
    assert r.data is not None
    return r.data


def edited(change: Any) -> bytes:
    doc = json.loads(sample())
    change(doc)
    return jcs_bytes(doc)  # canonical, so only the schema can object


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_schema_is_published_and_a_sample_validates() -> None:
    published = json.loads(PUBLISHED.read_text(encoding="utf-8"))
    assert published == MANIFEST_SCHEMA and published["$schema"].endswith("2020-12/schema")
    r = validate_manifest(sample(), published)
    assert (r.valid, r.errors, r.reason_code) == (True, (), None)
    assert r.as_json() == {"valid": True, "errors": []}
    assert validate_manifest(sample()).valid  # the default is the same published schema


# --- MANIFEST_INVALID (one negative test per error code) ----------------------------------------


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        (lambda d: d.pop("approval"), ""),
        (lambda d: d.__setitem__("schema", "jude-manifest/0.2"), "/schema"),
        (lambda d: d["files"][0].__setitem__("sha256", "XYZ"), "/files/0/sha256"),
        (lambda d: d["operations"][0].pop("effect"), "/operations/0"),
        (lambda d: d["operations"][0]["effect"].__setitem__("positive_surface", "up"),
         "/operations/0/effect/positive_surface"),
        (lambda d: d["frame"]["matrix"].pop(), "/frame/matrix"),
        (lambda d: d.__setitem__("extra", 1), ""),
        (lambda d: d["index_values"].append({"name": "CI", "value": 80.0, "unit": "%"}),
         "/index_values/0"),  # SAF-06: no value without its definition
    ],
)  # fmt: skip
def test_schema_violations_are_invalid(change: Any, pointer: str) -> None:
    r = validate_manifest(edited(change))
    assert (r.valid, r.reason_code) == (False, MANIFEST_INVALID)
    assert pointer in [e["pointer"] for e in r.errors]
    assert [e["pointer"] for e in r.errors] == sorted(e["pointer"] for e in r.errors)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json",
        b'{"a": 1, "a": 2}',  # duplicate key
        b'{"a": NaN}',
        '{"a": "\udcff"}'.encode("utf-8", "surrogatepass"),  # not valid UTF-8 text
        b"\xff\xfe{}",
    ],
)
def test_non_json_is_invalid(data: bytes) -> None:
    r = validate_manifest(data)
    assert not r.valid and r.errors[0]["message"].startswith("not a JSON file")


def test_reformatted_bytes_are_not_the_built_manifest() -> None:
    pretty = json.dumps(json.loads(sample()), indent=2, ensure_ascii=False).encode("utf-8")
    r = validate_manifest(pretty)
    assert not r.valid and "canonical" in r.errors[0]["message"]


def test_errors_are_capped_at_100() -> None:
    many = edited(lambda d: d.__setitem__("operations", [{"bad": i} for i in range(150)]))
    r = validate_manifest(many)
    assert not r.valid and len(r.errors) == 100


def test_contract() -> None:
    with pytest.raises(KernelContractError):
        validate_manifest("text")  # type: ignore[arg-type]


# --- properties ----------------------------------------------------------------------------------


@settings(max_examples=100, deadline=None)
@given(st.lists(st.sampled_from(["outward", "inward", "unchanged"]), max_size=6),
       st.dictionaries(st.text(min_size=1, max_size=6), st.floats(-9, 9, allow_nan=False),
                       max_size=3))  # fmt: skip
def test_property_every_built_manifest_validates(
    directions: list[str], params: dict[str, float]
) -> None:
    ops = [{"seq": i + 1, "type": "zone.relief", "op_version": 1, "category": None, "name": None,
            "params": params, "positive_surface": s} for i, s in enumerate(directions)]  # fmt: skip
    assert validate_manifest(sample(operations=ops)).valid


def test_errors_are_ordered_by_pointer() -> None:
    def change(d: dict[str, Any]) -> None:
        d["approval"]["approved_at_utc"] = "x"  # message "'x' does not match ..."
        d["created_at_utc"] = "a"  # message "'a' does not match ...": sorts first by message

    r = validate_manifest(edited(change))
    assert [e["pointer"] for e in r.errors] == ["/approval/approved_at_utc", "/created_at_utc"]
