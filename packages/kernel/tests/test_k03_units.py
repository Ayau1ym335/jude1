"""UT-FN-KFR-01 / PT-FN-KFR-01: scale to millimetres, op ``units.to_mm`` v1 (ALG-30).

Completion criteria:
- conversions are exact: bitwise equal to numpy multiplication;
- metamorphic: the cm file confirmed as 'cm' gives the same mm values as the mm file. The T7
  oracle states this holds "within DEC-025, not bit-exact: 25.4 and 1/10 are not dyadic".
"""

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import REGISTRY, Frame, KernelContractError, MeshArrays, OpStatus, decode
from jude_kernel.core import run as run_op
from jude_kernel.core.tolerances import GEOMETRIC_E_MM
from jude_kernel.k03_frames import UNIT_FACTORS, UNITS_TO_MM, RigidTransform, scale_to_mm
from jude_kernel.k08_replay import LoggedOp, mesh_geometry_sha256, replay, validate_params

T7 = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "T7" / "metamorphic_ellipsoid"
DIGEST = "sha256:" + "ef" * 32


def t7(name: str) -> MeshArrays:
    arrays, _meta = decode((T7 / f"{name}.jarr").read_bytes())
    return MeshArrays.create(arrays["V"], arrays["F"], frame=Frame.F_FILE)


def go(mesh: MeshArrays, params: dict[str, object]) -> object:
    return run_op(REGISTRY, UNITS_TO_MM, 1, {"mesh": mesh}, params, validate=validate_params,
                  image_digest=DIGEST)  # fmt: skip


BASE = t7("base")


# --- completion criteria -------------------------------------------------------------------------


@pytest.mark.parametrize(("unit", "factor"), [("mm", 1.0), ("cm", 10.0), ("m", 1000.0),
                                              ("inch", 25.4)])  # fmt: skip
def test_completion_criterion_each_factor_is_bitwise_numpy_multiplication(
    unit: str, factor: float
) -> None:
    assert UNIT_FACTORS[unit] == factor
    out = scale_to_mm(BASE.V, unit)
    assert np.array_equal(out.view(np.uint64), (BASE.V * factor).view(np.uint64))
    r = go(BASE, {"unit": unit})
    assert r.status is OpStatus.OK  # type: ignore[attr-defined]
    mesh = r.outputs["mesh"]  # type: ignore[attr-defined]
    assert np.array_equal(mesh.V.view(np.uint64), (BASE.V * factor).view(np.uint64))
    assert mesh.frame is Frame.F_SCAN and r.report == {"unit": unit, "factor": factor}  # type: ignore[attr-defined]


@pytest.mark.parametrize(("name", "unit"), [("unit_cm_to_mm", "cm"), ("unit_inch_to_mm", "inch")])
def test_completion_criterion_cm_and_inch_files_give_the_mm_values(name: str, unit: str) -> None:
    source = t7(name)  # the base mesh written in the source unit
    mm = go(source, {"unit": unit}).outputs["mesh"]  # type: ignore[attr-defined]
    assert np.array_equal(mm.F, BASE.F)
    dev = float(np.max(np.abs(mm.V - BASE.V)))
    assert dev <= GEOMETRIC_E_MM  # the T7 oracle: within DEC-025
    assert dev <= 1e-12  # in fact only the rounding of 1/10 and 25.4 (ALG-30 §5)


def test_mm_file_confirmed_mm_is_unchanged_bitwise() -> None:
    out = go(BASE, {"unit": "mm"}).outputs["mesh"]  # type: ignore[attr-defined]
    assert np.array_equal(out.V, BASE.V) and mesh_geometry_sha256(out) == mesh_geometry_sha256(
        MeshArrays.create(BASE.V, BASE.F, frame=Frame.F_SCAN)
    )


# --- PARAM_INVALID (one negative test per error code) and PARAM_NOT_SET ------------------------


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"unit": "km"}, "PARAM_INVALID"),
        ({"unit": "MM"}, "PARAM_INVALID"),
        ({"unit": 10}, "PARAM_INVALID"),
        ({"unit": "cm", "factor": 10}, "PARAM_INVALID"),  # no free factor: units only
        ({}, "PARAM_NOT_SET"),  # no default unit
    ],
)
def test_invalid_or_missing_unit_is_rejected(params: dict[str, object], code: str) -> None:
    r = go(BASE, params)
    assert (r.status, r.reason_code, r.outputs) == (OpStatus.REJECTED, code, {})  # type: ignore[attr-defined]


def test_scale_to_mm_refuses_an_unknown_unit() -> None:
    with pytest.raises(KernelContractError, match="unit"):
        scale_to_mm(BASE.V, "furlong")


def test_input_must_be_the_file_frame() -> None:
    scan = MeshArrays.create(BASE.V, BASE.F, frame=Frame.F_SCAN)
    r = go(scan, {"unit": "mm"})  # scaling twice would be a silent 10x error (SAF-04)
    assert (r.status, r.reason_code) == (OpStatus.FAILED, "KERNEL_EXCEPTION")  # type: ignore[attr-defined]


# --- ALG-30 invariants ---------------------------------------------------------------------------


def test_angles_topology_tags_and_attributes_are_unchanged() -> None:
    tags = np.ones(BASE.n_faces, np.uint8)
    attr = np.arange(BASE.n_vertices, dtype=np.float64)
    mesh = MeshArrays.create(BASE.V, BASE.F, frame=Frame.F_FILE, face_tags=tags,
                             vertex_attrs={"k": attr})  # fmt: skip
    out = go(mesh, {"unit": "inch"}).outputs["mesh"]  # type: ignore[attr-defined]
    assert np.array_equal(out.F, mesh.F) and np.array_equal(out.face_tags, tags)
    assert np.array_equal(out.vertex_attrs["k"], attr)

    def cosines(v: NDArray[np.float64]) -> NDArray[np.float64]:
        c = v[mesh.F]
        u, w = c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]
        dots: NDArray[np.float64] = np.einsum("ij,ij->i", u, w)
        return dots / (np.linalg.norm(u, axis=1) * np.linalg.norm(w, axis=1))

    assert np.allclose(cosines(out.V), cosines(mesh.V), rtol=0, atol=1e-12)


def test_registered_as_the_first_replay_step() -> None:
    spec = REGISTRY.get(UNITS_TO_MM, 1)
    assert spec is not None and spec.input_kinds == ("mesh",) == spec.output_kinds
    assert spec.topology_preserving and not spec.idempotent
    original = MeshArrays.create(t7("unit_cm_to_mm").V, BASE.F, frame=Frame.F_FILE)
    sha = mesh_geometry_sha256(original)
    r = replay(REGISTRY, original_sha=sha, blobs={sha: original},
               unit_op=LoggedOp(UNITS_TO_MM, 1, {"unit": "cm"}), cleanup_ops=[],
               frame=RigidTransform.create(np.eye(4), from_frame=Frame.F_SCAN,
                                           to_frame=Frame.F_ANAT),
               design_ops=[], closure=None, cache={}, image_digest=DIGEST)  # fmt: skip
    assert r.status is OpStatus.OK and r.geometry is not None
    assert np.array_equal(r.geometry.V, t7("unit_cm_to_mm").V * 10.0)
    assert r.steps[0].report == {"unit": "cm", "factor": 10.0}


# --- properties ----------------------------------------------------------------------------------

coord = st.floats(-1e6, 1e6, allow_nan=False)


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(coord, coord, coord), min_size=1, max_size=50),
       st.sampled_from(sorted(UNIT_FACTORS)))  # fmt: skip
def test_property_bitwise_numpy_and_relative_rounding_bound(
    pts: list[tuple[float, float, float]], unit: str
) -> None:
    v = np.array(pts, float)
    out = scale_to_mm(v, unit)
    s = UNIT_FACTORS[unit]
    assert np.array_equal(out.view(np.uint64), (v * s).view(np.uint64))
    exact = [[float(x) * s for x in row] for row in pts]  # Python float: the same IEEE product
    assert out.tolist() == exact
