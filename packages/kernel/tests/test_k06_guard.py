"""UT-FN-KOP-13 / PT-FN-KOP-13: post-operation guard (ALG-50; TSK-KOP-13-K).

Completion criterion: property-based random zones: every output is valid or rejected with a
reason (no silent repair). Plus one negative test per code, the benign and fold-inducing
zones of ALG-50, the exact decision near zero (IDR-18), and TC-SAF-09 (a rejected op leaves
the input geometry unchanged).
"""

from fractions import Fraction

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import Frame, KernelContractError, MeshArrays, OpOutcome
from jude_kernel.k02_validate import self_intersections
from jude_kernel.k06_ops import flipped_faces, guard_outcome, post_op_guard
from jude_kernel.k06_ops.guard import vertex_normals
from jude_kernel.k08_replay import mesh_geometry_sha256

BUDGET = 10**8
V, F = icosphere(3, 75.0)
F64 = np.asarray(F, np.int64)
CODES = {"NON_FINITE", "SELF_INTERSECTION_CREATED", "FACE_FLIPPED", "SIGN_CHECK_FAILED",
         "SELF_INTERSECTION_TIMEOUT"}  # fmt: skip


def zone(
    centre: int, radius: float, magnitude: float
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """A smooth zone: vertices within ``radius`` move along their normal, cosine fall-off."""
    v = np.array(V, dtype=np.float64)
    d = np.linalg.norm(v - v[centre], axis=1)
    ids = np.flatnonzero(d < radius)
    w = 0.5 * (1.0 + np.cos(np.pi * d[ids] / radius))
    v[ids] += (magnitude * w)[:, None] * vertex_normals(np.asarray(V), F64)[ids]
    return v, ids


def guard(v_out: NDArray[np.float64], f_out: NDArray[np.int64] = F64, **kw: object) -> object:
    return post_op_guard(V, F, v_out, f_out, max_pairs=BUDGET, **kw)  # type: ignore[arg-type]


# --- ALG-50 cases ---------------------------------------------------------------------------------


def test_benign_zone_is_accepted_and_reports_what_moved() -> None:
    v, ids = zone(0, 25.0, 3.0)
    r = guard(v, expected_sign=1, plateau=ids)
    assert r.passed and r.reason_code is None  # type: ignore[attr-defined]
    d = r.details  # type: ignore[attr-defined]
    assert d["moved_vertices"] == int(np.sum(np.any(v != V, axis=1)))
    assert d["pairs_before"] == d["pairs_after"] == 0 and d["flipped_faces"] == 0
    assert d["mean_displacement_mm"] > 0


def test_fold_inducing_edit_is_rejected() -> None:
    v = np.array(V, dtype=np.float64)
    v[40] = -1.5 * v[40]  # through the opposite side (as T3/self_intersection)
    r = guard(v)
    assert (r.passed, r.reason_code) == (False, "SELF_INTERSECTION_CREATED")  # type: ignore[attr-defined]
    assert r.details["pairs_after"] > r.details["pairs_before"] == 0  # type: ignore[attr-defined]
    assert r.details["samples"]  # type: ignore[attr-defined]


def test_wrong_sign_is_rejected() -> None:
    v, ids = zone(0, 25.0, 3.0)  # outward
    r = guard(v, expected_sign=-1, plateau=ids)
    assert r.reason_code == "SIGN_CHECK_FAILED"  # type: ignore[attr-defined]
    v_in, ids_in = zone(0, 25.0, -3.0)  # inward, as promised
    assert guard(v_in, expected_sign=-1, plateau=ids_in).passed  # type: ignore[attr-defined]


def test_no_displacement_fails_a_signed_op() -> None:
    v = np.array(V, dtype=np.float64)
    v[1] += 0.01 * vertex_normals(np.asarray(V), F64)[1]  # something moved, not the plateau
    r = guard(v, expected_sign=1, plateau=np.array([0]))
    assert r.reason_code == "SIGN_CHECK_FAILED" and r.details["mean_displacement_mm"] == 0.0  # type: ignore[attr-defined]


def test_non_finite_output_is_rejected_first() -> None:
    v = np.array(V, dtype=np.float64)
    v[3, 1] = np.nan
    v[40] = -1.5 * v[40]  # would also intersect: the finite check comes first
    r = guard(v)
    assert r.reason_code == "NON_FINITE" and r.details["non_finite_vertices"] == 1  # type: ignore[attr-defined]


def test_a_flip_without_intersection_is_face_flipped() -> None:
    tri = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])
    f = np.array([[0, 1, 2]])
    swapped = tri[[0, 2, 1]]  # the same triangle, wound the other way: no intersection
    r = post_op_guard(tri, f, swapped, f, max_pairs=BUDGET)
    assert r.reason_code == "FACE_FLIPPED" and r.details["samples"] == [0]


def test_a_collapsed_face_is_face_flipped() -> None:
    v = np.array(V, dtype=np.float64)
    a, b, _ = F64[0]
    v[a] = v[b]  # face 0 loses its area
    r = guard(v)
    assert r.reason_code in {"FACE_FLIPPED", "SELF_INTERSECTION_CREATED"}  # type: ignore[attr-defined]
    assert 0 in flipped_faces(np.asarray(V), v, F64)


def test_zero_move_op_passes_without_testing() -> None:
    r = guard(np.array(V, dtype=np.float64))
    assert r.passed and r.details == {"moved_vertices": 0, "affected_faces": 0}  # type: ignore[attr-defined]


def test_an_op_moving_every_vertex_gets_the_full_test() -> None:
    r = guard(np.asarray(V) + np.array([1.0, -2.0, 0.5]))
    assert r.passed and r.details["full_test"] is True  # type: ignore[attr-defined]
    assert r.details["affected_faces"] == F64.shape[0]  # type: ignore[attr-defined]


def test_over_budget_cannot_vouch_for_the_op() -> None:
    v, _ = zone(0, 25.0, 3.0)
    r = post_op_guard(V, F, v, F64, max_pairs=1)
    assert r.reason_code == "SELF_INTERSECTION_TIMEOUT"


def test_appended_faces_and_vertices_are_checked_too() -> None:
    open_f = F64[1:]  # a hole of one face
    filled = np.concatenate([open_f, F64[:1]])  # the fill appends the missing face
    assert post_op_guard(V, open_f, V, filled, max_pairs=BUDGET).passed
    doubled = np.concatenate([F64, F64[5:6]])  # an appended copy of a face: no vertex moved
    r0 = post_op_guard(V, F, V, doubled, max_pairs=BUDGET)
    assert (r0.reason_code, r0.details["moved_vertices"]) == ("SELF_INTERSECTION_CREATED", 0)
    far = -2.0 * np.asarray(V)[F64[0]].mean(axis=0, keepdims=True)  # beyond the far side
    v = np.concatenate([np.asarray(V), far])
    bad = np.concatenate([open_f, [[F64[0, 0], F64[0, 1], v.shape[0] - 1]]])  # crosses the shell
    r = post_op_guard(V, open_f, v, bad, max_pairs=BUDGET)
    assert r.reason_code == "SELF_INTERSECTION_CREATED"


def test_flip_sign_is_exact_near_zero() -> None:  # IDR-18: threshold 0, exact fallback
    f = np.array([[0, 1, 2]])
    v0 = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])  # n = (0, 0, 1)
    tiny = 2.0**-60
    tilted = np.array([[0.0, 0, 0], [1, 0, tiny], [0, 1, 0]])  # n' = (-tiny, 0, 1): still up
    assert flipped_faces(v0, tilted, f).size == 0
    upright = np.array([[0.0, 0, 0], [1, 0, 0], [0, 0, 1]])  # n' = (0, -1, 0): exactly 90°
    assert flipped_faces(v0, upright, f).tolist() == [0]  # n · n' = 0 counts as flipped
    slight = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, -tiny]])  # n · n' = 1 > 0
    assert flipped_faces(v0, slight, f).size == 0


def exact_flip(v0: NDArray[np.float64], v1: NDArray[np.float64], tri: list[int]) -> bool:
    def normal(v: NDArray[np.float64]) -> list[Fraction]:
        a, b, c = ([Fraction(float(x)) for x in v[i]] for i in tri)
        u = [b[k] - a[k] for k in range(3)]
        w = [c[k] - a[k] for k in range(3)]
        return [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]

    n0, n1 = normal(v0), normal(v1)
    if not any(n0):
        return False
    return sum(x * y for x, y in zip(n0, n1, strict=True)) <= 0


coord = st.floats(-100.0, 100.0, allow_nan=False)


@settings(max_examples=300, deadline=None)
@given(
    st.lists(st.tuples(coord, coord, coord), min_size=3, max_size=3),
    st.integers(0, 2),
    st.integers(0, 2),
    st.integers(-80, 0),
    st.floats(-1.0, 1.0),
)
def test_property_flip_decision_equals_exact_arithmetic(
    pts: list[tuple[float, float, float]], vertex: int, axis: int, exp: int, step: float
) -> None:
    """Nudges from 1 down to 2^-80 of a coordinate: the filter plus the rational fallback give
    exactly the rational answer, including dot products that are zero or within rounding."""
    v0 = np.array(pts, dtype=np.float64)
    v1 = v0.copy()
    v1[vertex, axis] += step * 2.0**exp
    f = np.array([[0, 1, 2]])
    assert (flipped_faces(v0, v1, f).size == 1) == exact_flip(v0, v1, [0, 1, 2])


def test_contract() -> None:
    with pytest.raises(KernelContractError):
        post_op_guard(V, F, V, F, max_pairs=0)
    with pytest.raises(KernelContractError):
        post_op_guard(V, F, V, F, max_pairs=BUDGET, expected_sign=1)  # no plateau
    with pytest.raises(KernelContractError):
        post_op_guard(V, F, V, F[::-1], max_pairs=BUDGET)  # input faces not kept in order
    with pytest.raises(KernelContractError):
        post_op_guard(V, F, np.asarray(V)[:-1], F[:1], max_pairs=BUDGET)  # vertex removed
    with pytest.raises(KernelContractError):
        post_op_guard(V, F, V, F, max_pairs=BUDGET, expected_sign=2, plateau=[0])


# --- guard_outcome and TC-SAF-09 ------------------------------------------------------------------


def test_guard_outcome_passes_or_rejects_without_geometry() -> None:
    mesh = MeshArrays.create(V, F, frame=Frame.F_ANAT)
    before = mesh_geometry_sha256(mesh)
    good, ids = zone(0, 25.0, 3.0)
    ok = guard_outcome(mesh, OpOutcome.ok({"mesh": MeshArrays.create(good, F, frame=Frame.F_ANAT)},
                                          {"op": "zone"}),
                       max_pairs=BUDGET, expected_sign=1, plateau=ids)  # fmt: skip
    assert ok.reason_code is None and ok.report["guard"]["passed"] is True
    assert ok.report["op"] == "zone"
    bad = np.array(V, dtype=np.float64)
    bad[40] = -1.5 * bad[40]
    out = guard_outcome(mesh, OpOutcome.ok({"mesh": MeshArrays.create(bad, F, frame=Frame.F_ANAT)}),
                        max_pairs=BUDGET)  # fmt: skip
    assert (out.reason_code, dict(out.outputs)) == ("SELF_INTERSECTION_CREATED", {})
    assert out.report["guard"]["reason_code"] == "SELF_INTERSECTION_CREATED"
    assert mesh_geometry_sha256(mesh) == before  # TC-SAF-09: the input is untouched
    already = OpOutcome.rejected("PARAM_INVALID")
    assert guard_outcome(mesh, already, max_pairs=BUDGET) is already


# --- completion criterion -------------------------------------------------------------------------


@settings(max_examples=60, deadline=None)
@given(st.integers(0, len(V) - 1), st.floats(5.0, 70.0), st.floats(-60.0, 60.0))
def test_completion_criterion_random_zones_are_valid_or_rejected_with_a_reason(
    centre: int, radius: float, magnitude: float
) -> None:
    v, ids = zone(centre, radius, magnitude)
    sign = 1 if magnitude > 0 else -1
    r = guard(v, expected_sign=sign, plateau=ids) if ids.size else guard(v)
    if r.passed:  # type: ignore[attr-defined]
        assert np.all(np.isfinite(v))
        assert self_intersections(v, F64, max_pairs=BUDGET).count == 0  # the sphere had none
        assert flipped_faces(np.asarray(V), v, F64).size == 0
    else:
        assert r.reason_code in CODES and r.details  # type: ignore[attr-defined]
