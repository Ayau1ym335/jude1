"""UT-FN-KVL-05 / PT-FN-KVL-05: self-intersection detection (ALG-11; TSK-KVL-05-K).

Completion criterion: the VER-08 self-intersection and ghost-layer fixtures report a count
equal to the oracle count. The fixtures that do intersect report a count > 0 (by the user's
decision of 2026-11-30, the crossing case is ``T3/ghost_layer_crossing``; ``T3/ghost_layer``
has two separate shells and reports 0). Clean phantoms report 0.

The oracle here is independent of the shipped numba path:
- **broad phase:** every pair, with an exact numpy box filter instead of the BVH;
- **narrow phase:** the rational Möller interval test (``rational_pair``), a different
  algorithm in exact rational arithmetic.

The CGAL oracle comparison is the nightly oracle stage (TSK-OPS-07-C).
"""

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate import SELF_INTERSECTION_TIMEOUT, rational_pair, self_intersections

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
BUDGET = 10**7


def load_jarr(path: Path) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    m = decode_mesh(path.read_bytes())
    return m.V, m.F


def load_stl(path: Path) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = path.read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F


def oracle(v: NDArray[np.float64], f: NDArray[np.int32]) -> set[tuple[int, int]]:
    """All pairs, exact box filter, rational narrow phase: shares no code with the numba path."""
    corners = v[f]
    lo, hi = corners.min(axis=1), corners.max(axis=1)
    out = set()
    for i in range(f.shape[0]):
        near = np.flatnonzero(np.all(lo[i + 1 :] <= hi[i], axis=1)
                              & np.all(hi[i + 1 :] >= lo[i], axis=1)) + i + 1  # fmt: skip
        for j in near.tolist():
            if rational_pair(v, f, i, j):
                out.add((i, j))
    return out


def found(v: NDArray[np.float64], f: NDArray[np.int32], **kw: object) -> set[tuple[int, int]]:
    r = self_intersections(v, f, max_pairs=BUDGET, **kw)
    assert r.pairs is not None
    return {(int(i), int(j)) for i, j in r.pairs}


# --- completion criterion ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["self_intersection", "ghost_layer_crossing"])
def test_completion_criterion_intersecting_fixtures_report_the_oracle_count(name: str) -> None:
    v, f = load_jarr(FIXTURES / "T3" / name / "mesh.jarr")
    expected = oracle(v, f)
    r = self_intersections(v, f, max_pairs=BUDGET)
    assert r.count == len(expected) > 0
    assert found(v, f) == expected


def test_completion_criterion_separate_ghost_shell_reports_zero() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "ghost_layer" / "mesh.jarr")
    assert oracle(v, f) == set()
    assert self_intersections(v, f, max_pairs=BUDGET).count == 0


@pytest.mark.parametrize(
    "name", ["icosphere_s4_r75", "icosphere_s5_r75", "ellipsoid_s4", "ellipsoid_asym_s4",
             "torus_R60_r20"],
)  # fmt: skip
def test_completion_criterion_clean_phantoms_report_zero(name: str) -> None:
    v, f = load_stl(FIXTURES / "T1" / name / "mesh.stl")
    r = self_intersections(v, f, max_pairs=BUDGET)
    assert (r.count, r.degenerate_faces, r.samples) == (0, 0, ())
    assert r.candidate_pairs > 0  # the neighbours were really tested


@pytest.mark.parametrize(
    "name", ["degenerate_faces", "duplicate_faces", "duplicate_vertices", "extra_component",
             "flipped_faces", "hole_one_ring", "nonmanifold_edge", "nonmanifold_vertex"],
)  # fmt: skip
def test_every_t3_mesh_fixture_matches_the_oracle(name: str) -> None:
    v, f = load_jarr(FIXTURES / "T3" / name / "mesh.jarr")
    assert found(v, f) == oracle(v, f)


def test_duplicate_faces_count_once_each() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "duplicate_faces" / "mesh.jarr")
    import json

    meta = json.loads((FIXTURES / "T3" / "duplicate_faces.json").read_text())["defects"]
    assert self_intersections(v, f, max_pairs=BUDGET).count == meta["duplicate_faces"]


def test_degenerate_faces_are_counted_not_tested() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "degenerate_faces" / "mesh.jarr")
    r = self_intersections(v, f, max_pairs=BUDGET)
    assert r.degenerate_faces > 0 and r.count == len(oracle(v, f))


# --- ALG-11 hand-built pairs ---------------------------------------------------------------------

T = [[0.0, 0, 0], [2, 0, 0], [0, 2, 0]]


@pytest.mark.parametrize(
    ("extra", "faces", "expected"),
    [
        ([[0.5, 0.5, -1], [0.5, 0.5, 1], [2, 2, 0.5]], [[0, 1, 2], [3, 4, 5]], 1),  # crossing
        ([[0, 0, 1], [2, 0, 1], [0, 2, 1]], [[0, 1, 2], [3, 4, 5]], 0),  # parallel, apart
        ([[0.5, 0.5, 0], [3, 3, 1], [3, 0, 1]], [[0, 1, 2], [3, 4, 5]], 1),  # touching vertex
        ([[1, -1, 0], [1, 1, 0], [3, 0, 1]], [[0, 1, 2], [3, 4, 5]], 1),  # touching edge
        ([[0.5, 0.5, 0], [3, 0.5, 0], [0.5, 3, 0]], [[0, 1, 2], [3, 4, 5]], 1),  # coplanar overlap
        ([[3, 3, 0], [5, 3, 0], [3, 5, 0]], [[0, 1, 2], [3, 4, 5]], 0),  # coplanar disjoint
        ([[0.2, 0.2, 0], [0.4, 0.2, 0], [0.2, 0.4, 0]], [[0, 1, 2], [3, 4, 5]], 1),  # contained
        ([[1, 1.5, 0]], [[0, 1, 2], [0, 1, 3]], 1),  # shared-edge fold
        ([[1, -1, 0]], [[0, 1, 2], [1, 0, 3]], 0),  # shared edge, flat
        ([[1, -1, 1]], [[0, 1, 2], [1, 0, 3]], 0),  # shared edge, hinge
        ([[1, 0.2, -1], [0.2, 1, 1]], [[0, 1, 2], [0, 3, 4]], 1),  # shared-vertex crossing
        ([[-1, -1, 1], [-1, 0, 1]], [[0, 1, 2], [0, 3, 4]], 0),  # shared vertex only
        ([[1, 1, 0], [0.5, 1, 0]], [[0, 1, 2], [0, 3, 4]], 1),  # shared vertex, coplanar overlap
        ([], [[0, 1, 2], [0, 2, 1]], 1),  # duplicate face, other winding
    ],
)
def test_hand_built_pairs(extra: list[list[float]], faces: list[list[int]], expected: int) -> None:
    v, f = np.array([*T, *extra], float), np.array(faces, np.int32)
    assert self_intersections(v, f, max_pairs=BUDGET).count == expected
    assert int(rational_pair(v, f, 0, 1)) == expected


def test_one_ulp_ghost_layer() -> None:  # ALG-11 edge: triangles offset by 1 ulp
    z = np.nextafter(0.0, 1.0)
    v = np.array([*T, [0.5, 0.5, z], [3, 0.5, z], [0.5, 3, z]], float)
    f = np.array([[0, 1, 2], [3, 4, 5]], np.int32)
    assert self_intersections(v, f, max_pairs=BUDGET).count == 0  # parallel, never touching
    v[5, 2] = -1.0  # one corner dips below: it now crosses
    assert self_intersections(v, f, max_pairs=BUDGET).count == 1


def test_samples_carry_faces_and_centroid() -> None:
    v = np.array([*T, [0.5, 0.5, -1], [0.5, 0.5, 1], [2, 2, 0.5]], float)
    r = self_intersections(v, np.array([[0, 1, 2], [3, 4, 5]], np.int32), max_pairs=BUDGET)
    (s,) = r.samples
    assert s["faces"] == [0, 1] and np.allclose(s["point"], v.mean(axis=0))
    doc = r.as_json()
    assert doc["self_intersecting_pairs"] == 1 and doc["samples"] == [s]


def test_samples_are_capped_at_100() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "ghost_layer_crossing" / "mesh.jarr")
    r = self_intersections(v, f, max_pairs=BUDGET)
    assert r.count is not None and len(r.samples) == min(100, r.count)
    assert [s["faces"] for s in r.samples] == [list(map(int, p)) for p in r.pairs[:100]]  # type: ignore[index]


# --- exactness domain, budget, incremental mode -------------------------------------------------


def test_out_of_domain_coordinates_use_the_rational_method() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "self_intersection" / "mesh.jarr")
    tiny = v * 2.0**-230  # exact scaling; every non-zero coordinate leaves the exact domain
    assert found(tiny, f) == found(v, f)


def test_budget_exceeded_is_never_reported_as_zero() -> None:  # SELF_INTERSECTION_TIMEOUT
    v, f = load_stl(FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.stl")
    full = self_intersections(v, f, max_pairs=BUDGET)
    r = self_intersections(v, f, max_pairs=full.candidate_pairs - 1)
    assert (r.reason_code, r.count, r.pairs) == (SELF_INTERSECTION_TIMEOUT, None, None)
    assert r.as_json()["self_intersecting_pairs"] is None
    assert self_intersections(v, f, max_pairs=full.candidate_pairs).count == 0  # inclusive


def test_incremental_mode_equals_the_full_result_restricted() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "self_intersection" / "mesh.jarr")
    full = found(v, f)
    touched = [*sorted({i for p in full for i in p})[:3], 0, 1]
    sub = found(v, f, faces=np.array(touched))
    assert sub == {p for p in full if p[0] in touched or p[1] in touched}
    assert found(v, f, faces=np.array([], np.int64)) == set()


@pytest.mark.parametrize(
    "call",
    [
        lambda v, f: self_intersections(v, f, max_pairs=0),
        lambda v, f: self_intersections(v, f, max_pairs=True),
        lambda v, f: self_intersections(v, f, max_pairs=10, faces=np.array([[0]])),
        lambda v, f: self_intersections(v, f, max_pairs=10, faces=np.array([99])),
        lambda v, f: self_intersections(v, f, max_pairs=10, faces=np.array([0.5])),
    ],
)
def test_contract(call: object) -> None:
    v, f = np.array(T, float), np.array([[0, 1, 2]], np.int32)
    with pytest.raises(KernelContractError):
        call(v, f)  # type: ignore[operator]


def test_inputs_stay_writable() -> None:
    v, f = np.array(T, float), np.array([[0, 1, 2]], np.int32)
    self_intersections(v, f, max_pairs=1)
    assert v.flags.writeable and f.flags.writeable


def test_empty_and_single_face_meshes() -> None:
    assert self_intersections(np.zeros((0, 3)), np.zeros((0, 3), np.int32), max_pairs=1).count == 0
    assert self_intersections(np.array(T), np.array([[0, 1, 2]], np.int32), max_pairs=1).count == 0


# --- invariants (properties) ---------------------------------------------------------------------


def test_invariant_under_face_permutation_axis_permutation_and_power_of_two_scaling() -> None:
    v, f = load_jarr(FIXTURES / "T3" / "ghost_layer_crossing" / "mesh.jarr")
    base = self_intersections(v, f, max_pairs=BUDGET).count
    perm = np.argsort((np.arange(f.shape[0]) * 7919) % f.shape[0], kind="stable")  # fixed shuffle
    assert self_intersections(v, f[perm], max_pairs=BUDGET).count == base
    for axes in ([1, 2, 0], [2, 1, 0], [0, 2, 1]):
        assert self_intersections(v[:, axes], f, max_pairs=BUDGET).count == base
    for k in (-8, 5, 60):
        assert self_intersections(v * 2.0**k, f, max_pairs=BUDGET).count == base


coord = st.sampled_from([-1.0, -0.5, 0.0, 0.5, 1.0, 2.0])  # few values: many exact ties


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(coord, coord, coord), min_size=6, max_size=10), st.data())
def test_property_numba_path_equals_the_rational_oracle(
    pts: list[tuple[float, float, float]], data: st.DataObject
) -> None:
    v = np.array(pts, float)
    n = v.shape[0]
    tri = st.lists(st.integers(0, n - 1), min_size=3, max_size=3, unique=True)
    f = np.array(data.draw(st.lists(tri, min_size=2, max_size=6)), np.int32)
    assert found(v, f) == oracle(v, f)
