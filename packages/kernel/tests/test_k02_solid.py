"""UT-FN-KVL-07 / PT-FN-KVL-07: composite solid validity, validate.solid (ALG-13; TSK-KVL-07-K).

Completion criterion: each VER-08 defect type fails the matching check; valid phantoms pass all.
The T3 table also pins every *other* check, so a defect that trips more checks than its own does
so for a stated reason (a compound defect), never silently.
"""

import itertools
import json
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_fixtures.geometry import ellipsoid, icosphere, torus
from jude_kernel.core import Frame, KernelContractError, MeshArrays, OpStatus, decode_mesh, run
from jude_kernel.core.registry import REGISTRY
from jude_kernel.k02_validate import edge_topology, validate_solid
from jude_kernel.k08_replay import geometry_sha256, validate_params
from jude_kernel.ops.validate_solid import VALIDATE_SOLID

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
BUDGET = 1_000_000  # candidate-pair cap for the tests; the deployment sets its own
DIGEST = "sha256:" + "0" * 64
BLOCKING = ("C1", "C2", "C3", "C4", "C5")


def t3(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    m = decode_mesh((FIXTURES / "T3" / name / "mesh.jarr").read_bytes())
    return m.V, m.F


# --- completion criterion ------------------------------------------------------------------------

# fixture -> the blocking checks it fails; the defect's own check first, then why any other fails
VER08 = {
    "flipped_faces": {"C5"},
    "hole_one_ring": {"C1"},
    "self_intersection": {"C3"},
    "extra_component": {"C4"},
    "ghost_layer": {"C4"},  # a separate inner shell: a second component, no crossing
    "ghost_layer_crossing": {"C3", "C4"},  # the shifted shell also crosses the outer one
    "nonmanifold_edge": {"C2", "C1"},  # the fin's other edges are boundary edges
    "nonmanifold_vertex": {"C2", "C4"},  # two shells joined at one vertex: two edge components
    "duplicate_faces": {"C2", "C3"},  # 3 faces per edge, and a copy meets its original
    "duplicate_vertices": {"C1", "C3"},  # split seams: boundary edges that touch each other
    "degenerate_faces": {"C4"},  # zero-area faces split the edge graph; D1 reports them
}


@pytest.mark.parametrize(("name", "fails"), sorted(VER08.items()))
def test_completion_criterion_each_defect_fails_its_check(name: str, fails: set[str]) -> None:
    report = validate_solid(*t3(name), max_pairs=BUDGET)
    assert set(report.failed) == fails
    assert not report.passed
    assert report.failed == tuple(c for c in BLOCKING if c in fails)  # fixed check order
    d1 = report.check("D1")
    assert not d1.blocking
    assert d1.passed == (name != "degenerate_faces")


def valid_phantoms() -> dict[str, tuple[NDArray[np.float64], NDArray[np.int64]]]:
    return {
        "icosphere_s3": icosphere(3, 75.0),
        "icosphere_s4": icosphere(4, 75.0),
        "ellipsoid": ellipsoid(3, 80.0, 65.0, 55.0, rot=(0.6, 0.8)),
        "torus": torus(60.0, 20.0, 48, 24),  # genus 1: still a valid closed solid
        "tetrahedron": (
            np.array([[0.0, 0, 0], [3, 0, 0], [0, 4, 0], [0, 0, 5]]),
            np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]]),
        ),
    }


@pytest.mark.parametrize("name", sorted(valid_phantoms()))
def test_completion_criterion_valid_phantoms_pass_all(name: str) -> None:
    v, f = valid_phantoms()[name]
    report = validate_solid(v, f, max_pairs=BUDGET)
    assert report.passed and report.failed == ()
    assert all(c.passed for c in report.checks)  # D1 too
    c5 = report.check("C5").value
    assert isinstance(c5, float) and c5 > 0
    assert [c.value for c in report.checks if c.id != "C5"] == [0, 0, 0, 1, 0]


def test_generated_t1_phantom_passes_when_present() -> None:
    path = FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.jarr"
    if not path.exists():
        pytest.skip("generated T1 fixture absent")
    m = decode_mesh(path.read_bytes())
    assert validate_solid(m.V, m.F, max_pairs=BUDGET).passed


# --- each check on its own -----------------------------------------------------------------------


def test_inward_mesh_fails_orientation_only() -> None:
    v, f = icosphere(3, 75.0)
    report = validate_solid(v, f[:, ::-1], max_pairs=BUDGET)
    assert report.failed == ("C5",)
    value = report.check("C5").value
    assert isinstance(value, float) and value < 0


def test_open_mesh_has_no_volume_but_is_not_called_inward() -> None:
    v, f = icosphere(2, 75.0)
    report = validate_solid(v, f[1:], max_pairs=BUDGET)
    assert report.failed == ("C1",) and report.check("C5").value is None


def test_zero_volume_sliver_fails_orientation() -> None:  # ALG-13 edge case: volume ≈ 0
    v = np.array([[0.0, 0, 0], [3, 0, 0], [0, 4, 0], [1, 1, 0]])  # all four points coplanar
    f = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    report = validate_solid(v, f, max_pairs=BUDGET)
    assert "C5" in report.failed and report.check("C5").value == 0.0


def test_over_budget_is_never_a_pass() -> None:
    v, f = icosphere(3, 75.0)
    report = validate_solid(v, f, max_pairs=1)
    c3 = report.check("C3")
    assert (c3.value, c3.passed, c3.reason_code) == (None, False, "SELF_INTERSECTION_TIMEOUT")
    assert report.failed == ("C3",) and not report.passed


def test_empty_mesh_is_not_a_solid() -> None:
    report = validate_solid(np.zeros((0, 3)), np.zeros((0, 3), np.int64), max_pairs=BUDGET)
    assert report.failed == ("C4", "C5")


def test_two_closed_shells_fail_components_only() -> None:
    v, f = icosphere(2, 75.0)
    report = validate_solid(np.concatenate([v, v + 500.0]), np.concatenate([f, f + len(v)]),
                            max_pairs=BUDGET)  # fmt: skip
    assert report.failed == ("C4",) and report.check("C4").value == 2


def test_closed_non_manifold_vertex_counts_in_c2() -> None:
    v, f = icosphere(2, 75.0)
    w = v + np.array([150.0, 0.0, 0.0])  # touches the first sphere at one point
    top = int(np.argmax(v[:, 0]))
    join = int(np.argmin(w[:, 0]))
    w = np.delete(w, join, axis=0)
    g = f + len(v)
    g = np.where(g == join + len(v), top, np.where(g > join + len(v), g - 1, g))
    report = validate_solid(np.concatenate([v, w]), np.concatenate([f, g]), max_pairs=BUDGET)
    assert edge_topology(np.concatenate([v, w]), np.concatenate([f, g])).non_manifold_vertices == 1
    assert report.check("C2").value == 1 and "C2" in report.failed


# --- report shape, op, contract ------------------------------------------------------------------


def test_report_is_validity_1_bound_to_the_geometry() -> None:
    v, f = icosphere(2, 75.0)
    doc = validate_solid(v, f, max_pairs=BUDGET).as_json()
    assert doc["schema"] == "validity/1" and doc["passed"] is True
    assert doc["geometry_sha"] == geometry_sha256(v, f.astype(np.int32))
    assert doc["kernel_version"] == "0.1.0"
    assert [c["id"] for c in doc["checks"]] == ["C1", "C2", "C3", "C4", "C5", "D1"]
    assert {c["label_ru"] for c in doc["checks"]} == {"геометрическая проверка"}  # FR-082
    assert [c["blocking"] for c in doc["checks"]] == [True] * 5 + [False]
    json.dumps(doc, allow_nan=False)  # plain JSON values only


def test_registered_op_runs_through_the_if03_runner() -> None:
    v, f = icosphere(2, 75.0)
    mesh = MeshArrays.create(v, f, frame=Frame.F_ANAT)
    ok = run(REGISTRY, VALIDATE_SOLID, 1, {"mesh": mesh}, {"max_pairs": BUDGET},
             validate=validate_params, image_digest=DIGEST)  # fmt: skip
    assert ok.status is OpStatus.OK and dict(ok.outputs) == {}
    assert ok.report["passed"] is True and ok.report["geometry_sha"] == geometry_sha256(
        v, f.astype(np.int32)
    )
    missing = run(REGISTRY, VALIDATE_SOLID, 1, {"mesh": mesh}, {},
                  validate=validate_params, image_digest=DIGEST)  # fmt: skip
    assert (missing.status, missing.reason_code) == (OpStatus.REJECTED, "PARAM_NOT_SET")
    for bad in (0, True, 1.5, "10"):
        r = run(REGISTRY, VALIDATE_SOLID, 1, {"mesh": mesh}, {"max_pairs": bad},
                validate=validate_params, image_digest=DIGEST)  # fmt: skip
        assert (r.status, r.reason_code) == (OpStatus.REJECTED, "PARAM_INVALID")
    lod = MeshArrays.create(v, f, frame=Frame.F_ANAT, display_only=True)
    with pytest.raises(KernelContractError):  # INV-10: a display LOD is never validated as solid
        run(REGISTRY, VALIDATE_SOLID, 1, {"mesh": lod}, {"max_pairs": BUDGET},
            validate=validate_params, image_digest=DIGEST)  # fmt: skip


def test_contract() -> None:
    v, f = icosphere(1, 75.0)
    for bad in (0, -1, True, 2.0, None):
        with pytest.raises(KernelContractError):
            validate_solid(v, f, max_pairs=bad)  # type: ignore[arg-type]
    with pytest.raises(KernelContractError):
        validate_solid(v[:, :2], f, max_pairs=10)
    with pytest.raises(KernelContractError):
        validate_solid(v, np.array([[0, 1, 999]]), max_pairs=10)


# --- invariants ----------------------------------------------------------------------------------

V3, F3 = icosphere(3, 75.0)
PERMS = list(itertools.permutations(range(3)))


@settings(max_examples=40, deadline=None)
@given(
    st.sampled_from(PERMS),
    st.sampled_from([-1.0, 1.0]),
    st.integers(-6, 6),
    st.tuples(*(st.integers(-1000, 1000),) * 3),
    st.randoms(use_true_random=False),
)
def test_property_exact_transforms_and_face_order_keep_every_verdict(
    perm: tuple[int, int, int], sign: float, exp: int, shift: tuple[int, int, int], rnd: object
) -> None:
    """Metamorphic (GEOMETRY_TESTING_STRATEGY §5): axis permutation, power-of-two scale and an
    integer shift are exact in float64, so every check gives the same verdict. A mirror keeps
    every verdict except orientation (an odd permutation or a sign flip turns the solid
    inside-out), and reversing the winding restores it. Face order never matters."""
    v = V3[:, list(perm)] * (2.0**exp) + np.array(shift, dtype=np.float64)
    odd = sum(1 for i in range(3) for j in range(i + 1, 3) if perm[i] > perm[j]) % 2 == 1
    v[:, 0] *= sign
    mirrored = odd != (sign < 0)
    order = list(range(F3.shape[0]))
    rnd.shuffle(order)  # type: ignore[attr-defined]
    f = F3[order]
    f = f[:, ::-1] if mirrored else f
    report = validate_solid(v, f, max_pairs=BUDGET)
    assert report.passed, report.as_json()
    flipped = validate_solid(v, f[:, ::-1], max_pairs=BUDGET)
    assert flipped.failed == ("C5",)


@settings(max_examples=25, deadline=None)
@given(st.sets(st.integers(0, F3.shape[0] - 1), min_size=1, max_size=40))
def test_property_removing_faces_never_passes(removed: set[int]) -> None:
    keep = np.ones(F3.shape[0], bool)
    keep[list(removed)] = False
    report = validate_solid(V3, F3[keep], max_pairs=BUDGET)
    assert not report.passed and "C1" in report.failed
    assert report.check("C5").value is None  # open: no volume


@pytest.mark.parametrize(
    "first",
    ["jude_kernel.ops.validate_solid", "jude_kernel.k02_validate.solid", "jude_kernel.core",
     "jude_kernel.shared.predicates", "jude_kernel.k08_replay", "jude_kernel.k03_frames.units",
     "jude_kernel.ops.positive_close_base", "jude_kernel.k06_ops.base_closure",
     "jude_kernel.shared.polygon", "jude_kernel.k01_io.obj_parse",
     "jude_kernel.ops.cleanup_remove_faces", "jude_kernel.k06_ops.remove_faces",
     "jude_kernel.ops.cleanup_fill_holes", "jude_kernel.k06_ops.hole_fill",
     "jude_kernel.ops.cleanup_decimate", "jude_kernel.k06_ops.decimate"],
)  # fmt: skip
def test_registry_builds_whichever_kernel_module_is_imported_first(first: str) -> None:
    """core.registry imports the op specs while core initialises: no order may hit a cycle."""
    import subprocess
    import sys

    code = (f"import {first}\nfrom jude_kernel.core.registry import REGISTRY\n"
            "print(sorted(s.type for s in REGISTRY))")  # fmt: skip
    argv = [sys.executable, "-c", code]  # fixed module names from the list above
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    assert out.strip() == (
        "['cleanup.decimate', 'cleanup.fill_holes', 'cleanup.remove_faces', 'positive.close_base',"
        " 'units.to_mm', 'validate.solid']"
    )
