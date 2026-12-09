"""UT-FN-SCN-04 (worker half): the ``scan.to_mm.v1`` handler (TSK-SCN-04-B; FR-012, SAF-04;
ALG-30).

Completion criterion: x10 / x25.4 / x1000 conversions exact, i.e. bitwise numpy's product of
the parsed vertices with the unit's factor; faces (topology) unchanged, so angles too. The
unit is never defaulted. The parse report carries the file-unit bounding box the candidates
are shown from. Synthetic fixtures only (T4).
"""

import hashlib
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from jude_kernel.core import OpStatus, decode_mesh
from jude_kernel.core.jarr import encode_mesh
from jude_kernel.k03_frames.units import UNIT_FACTORS
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.scn import MM_OUTPUT, OUTPUT, SCAN_TO_MM, parse_handler, to_mm_handler

T4 = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "T4" / "format_set"
DIGEST = "sha256:" + "c" * 64


def parsed() -> Any:
    data = (T4 / "sphere_binary.stl").read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    r = parse_handler(DIGEST)({"inputs": [sha], INPUT_BLOBS: {sha: data},
                               "params": {"scan_id": "s", "max_faces": 1000}})  # fmt: skip
    assert r.status is OpStatus.OK
    return r


def scale(params: dict[str, Any]) -> tuple[Any, Any]:
    source = parsed().outputs[OUTPUT]
    blob = encode_mesh(source)
    sha = hashlib.sha256(blob).hexdigest()
    payload = {"inputs": [sha], INPUT_BLOBS: {sha: blob}, "params": {"scan_id": "s", **params}}
    return decode_mesh(blob), to_mm_handler(DIGEST)(payload)


@pytest.mark.parametrize("unit", ["mm", "cm", "m", "inch"])
def test_completion_criterion_each_conversion_is_exact(unit: str) -> None:
    source, r = scale({"unit": unit})
    assert r.status is OpStatus.OK, r.reason_code
    mesh = r.outputs[MM_OUTPUT]
    s = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4}[unit]
    assert s == UNIT_FACTORS[unit]
    expected = source.V * np.float64(s)
    assert mesh.V.dtype == np.float64
    assert mesh.V.tobytes() == expected.tobytes()  # bitwise
    assert np.array_equal(mesh.F, source.F)  # topology (hence angles) unchanged
    assert mesh.frame.value == "F_scan"
    rep = r.report
    assert (rep["unit"], rep["factor"], rep["op_type"], rep["op_version"]) == (
        unit, s, "units.to_mm", 1)  # fmt: skip
    assert rep["bbox_min"] == [float(x) for x in expected.min(axis=0)]
    assert rep["bbox_max"] == [float(x) for x in expected.max(axis=0)]
    assert r.op_type == "scan.to_mm" and r.image_digest == DIGEST


def test_metamorphic_a_cm_file_confirmed_cm_equals_the_mm_file() -> None:
    _, mm = scale({"unit": "mm"})
    _, cm = scale({"unit": "cm"})
    assert np.array_equal(cm.outputs[MM_OUTPUT].V, mm.outputs[MM_OUTPUT].V * 10.0)


@pytest.mark.parametrize(("params", "code"), [({}, "PARAM_NOT_SET"),
                                              ({"unit": "ft"}, "PARAM_INVALID"),
                                              ({"unit": None}, "PARAM_INVALID")])  # fmt: skip
def test_the_unit_is_never_defaulted(params: dict[str, Any], code: str) -> None:
    _, r = scale(params)
    assert (r.status, r.reason_code) == (OpStatus.REJECTED, code)
    assert r.outputs == {}


def test_the_parse_report_carries_the_file_bounding_box() -> None:
    r = parsed()
    V = r.outputs[OUTPUT].V  # noqa: N806 - DS-01
    assert r.report["bbox_min"] == [float(x) for x in V.min(axis=0)]
    assert r.report["bbox_max"] == [float(x) for x in V.max(axis=0)]


def test_the_handler_is_registered() -> None:
    from jude_worker.jobs.handlers import make_handlers

    assert SCAN_TO_MM in make_handlers(DIGEST)
