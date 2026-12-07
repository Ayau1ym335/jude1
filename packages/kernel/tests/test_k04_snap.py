"""UT-FN-KAN-01 / PT-FN-KAN-01: closest-point snap to surface (ALG-33; TSK-KAN-01-K; IDR-10).

Completion criteria: stored anchors lie on the surface (distance < 1e-6 mm); a brute-force
comparison on 10^4 random hints gives identical face/bary. The brute force below visits every
face with the BVH's own exact triangle primitive and the explicit tie rule (smallest face_id at
equal squared distance), so it checks the tree and the snap, not a second formula. Ties against
the T14 truth (tie sets with the face the rule returns); Voronoi regions on one triangle.
"""

import json
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k04_anchors import Anchor, evaluate_anchors, snap_all, snap_to_surface
from jude_kernel.shared.bvh import build_bvh, closest_point_triangle
from jude_kernel.shared.jit import kernel_jit

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
MESHES = ["icosphere_s4_r75", "ellipsoid_asym_s4", "torus_R60_r20"]
TRI_V = np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0], [0.0, 4.0, 0.0]])
TRI_F = np.array([[0, 1, 2]])


def load(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = (FIXTURES / "T1" / name / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F.astype(np.int32)


@kernel_jit
def _brute(q: Any, v: Any, f: Any) -> tuple[Any, Any]:
    """(face, bary) of each query over every face; strictly smaller wins, so the first of a
    tie (the smallest face_id) is kept."""
    n = q.shape[0]
    face = np.full(n, -1, np.int32)
    bary = np.empty((n, 3))
    tmp = np.empty(6)
    for qi in range(n):
        best = np.inf
        for fi in range(f.shape[0]):
            d2, _ = closest_point_triangle(q[qi], v[f[fi, 0]], v[f[fi, 1]], v[f[fi, 2]], tmp)
            if d2 < best:
                best, face[qi] = d2, fi
                bary[qi, 0], bary[qi, 1], bary[qi, 2] = tmp[0], tmp[1], tmp[2]
    return face, bary


def hints(v: NDArray[np.float64], n: int, skip: int) -> NDArray[np.float64]:
    """Deterministic low-discrepancy hints (Halton) in the mesh box grown by a quarter."""
    unit = np.zeros((n, 3))
    idx = np.arange(skip, skip + n)
    for d, base in enumerate((2, 3, 5)):
        f, i = 1.0, idx.copy()
        while np.any(i > 0):
            f /= base
            unit[:, d] += f * (i % base)
            i //= base
    lo, hi = v.min(axis=0), v.max(axis=0)
    span = hi - lo
    out: NDArray[np.float64] = lo - 0.25 * span + unit * 1.5 * span
    return out


# --- completion criteria -------------------------------------------------------------------------


@pytest.mark.parametrize("name", MESHES)
def test_completion_criterion_brute_force_on_10k_hints_gives_identical_face_and_bary(
    name: str,
) -> None:
    v, f = load(name)
    q = hints(v, 10_000, skip=1 + len(name))
    anchors = snap_all(build_bvh(v, f), q)
    face, bary = _brute(q, v, f)
    assert [a.face_id for a in anchors] == face.tolist()
    assert np.array_equal(np.array([a.bary for a in anchors]), bary)


@pytest.mark.parametrize("name", MESHES)
def test_completion_criterion_stored_anchors_lie_on_the_surface(name: str) -> None:
    v, f = load(name)
    bvh = build_bvh(v, f)
    anchors = snap_all(bvh, hints(v, 2_000, skip=7))
    stored = [(a.face_id, a.bary) for a in anchors]  # what DATA-15 keeps
    x = evaluate_anchors(v, f, [s[0] for s in stored], [s[1] for s in stored])
    assert np.array_equal(x, np.array([a.xyz_mm for a in anchors]))  # bit-identical
    again = snap_all(bvh, x)  # each point snaps to itself
    assert max(a.snap_distance_mm for a in again) < 1e-6


# --- ties (T14) ----------------------------------------------------------------------------------

TIES = json.loads((FIXTURES / "T14" / "ties.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("query", sorted(TIES["closest_point_ties"]["queries"]))
def test_t14_ties_go_to_the_smallest_face_id(query: str) -> None:
    case = TIES["closest_point_ties"]["queries"][query]
    mesh = decode_mesh((FIXTURES / "T14" / "ties" / "cube_40.jarr").read_bytes())
    anchor = snap_to_surface(build_bvh(mesh.V, mesh.F), case["query"])
    assert anchor.face_id == case["face_by_tie_rule"]
    assert anchor.snap_distance_mm == case["distance"]


def test_the_tie_rule_follows_face_ids_not_file_positions() -> None:
    mesh = decode_mesh((FIXTURES / "T14" / "ties" / "cube_40.jarr").read_bytes())
    f = mesh.F[::-1].copy()  # the tied faces 2 and 3 become 9 and 8
    anchor = snap_to_surface(build_bvh(mesh.V, f), [20.0, 20.0, 60.0])
    assert anchor.face_id == 8


# --- Voronoi regions ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hint", "feature", "bary", "xyz", "distance"),
    [
        ([1.0, 1.0, 3.0], "face", (0.5, 0.25, 0.25), (1.0, 1.0, 0.0), 3.0),
        ([2.0, -3.0, 4.0], "edge_ab", (0.5, 0.5, 0.0), (2.0, 0.0, 0.0), 5.0),
        ([-3.0, 2.0, 0.0], "edge_ac", (0.5, 0.0, 0.5), (0.0, 2.0, 0.0), 3.0),
        ([3.0, 3.0, 0.0], "edge_bc", (0.0, 0.5, 0.5), (2.0, 2.0, 0.0), 2.0**0.5),
        ([-1.0, -1.0, 0.0], "vertex_a", (1.0, 0.0, 0.0), (0.0, 0.0, 0.0), 2.0**0.5),
        ([7.0, -4.0, 0.0], "vertex_b", (0.0, 1.0, 0.0), (4.0, 0.0, 0.0), 5.0),
        ([0.0, 7.0, 4.0], "vertex_c", (0.0, 0.0, 1.0), (0.0, 4.0, 0.0), 5.0),
    ],
)
def test_voronoi_regions_of_one_triangle(
    hint: list[float], feature: str, bary: tuple[float, ...], xyz: tuple[float, ...],
    distance: float,
) -> None:  # fmt: skip
    a = snap_to_surface(build_bvh(TRI_V, TRI_F), hint)
    assert (a.face_id, a.feature, a.bary, a.xyz_mm) == (0, feature, bary, xyz)
    assert a.snap_distance_mm == distance
    assert a.as_json() == {"face_id": 0, "bary": list(bary), "xyz_mm": list(xyz),
                           "snap_distance_mm": distance, "feature": feature}  # fmt: skip


@settings(max_examples=200, deadline=None)
@given(st.floats(0, 1), st.floats(0, 1))
def test_an_on_surface_point_snaps_to_itself(s: float, t: float) -> None:
    u, w = (s, t) if s + t <= 1 else (1 - s, 1 - t)
    p = np.array([[u, w, 1 - u - w]]) @ TRI_V  # a point of the triangle
    a = snap_to_surface(build_bvh(TRI_V, TRI_F), p[0])
    assert a.snap_distance_mm < 1e-12  # rounding of the barycentric evaluation only
    assert sum(a.bary) == pytest.approx(1.0, abs=4e-16)


def test_snapping_is_deterministic() -> None:
    v, f = load("icosphere_s4_r75")
    q = hints(v, 500, skip=3)
    first = [a.as_json() for a in snap_all(build_bvh(v, f), q)]
    assert all([a.as_json() for a in snap_all(build_bvh(v, f), q)] == first for _ in range(5))


# --- contract ------------------------------------------------------------------------------------


def test_contract_errors() -> None:
    bvh = build_bvh(TRI_V, TRI_F)
    with pytest.raises(KernelContractError, match="no faces"):
        snap_to_surface(build_bvh(TRI_V, np.zeros((0, 3), np.int32)), [0.0, 0.0, 0.0])
    with pytest.raises(KernelContractError, match=r"shape \(3,\)"):
        snap_to_surface(bvh, [0.0, 0.0])
    with pytest.raises(KernelContractError, match="finite"):
        snap_to_surface(bvh, [0.0, np.nan, 0.0])
    with pytest.raises(KernelContractError, match="one row per anchor"):
        evaluate_anchors(TRI_V, TRI_F, [0, 0], [[1.0, 0.0, 0.0]])
    with pytest.raises(KernelContractError, match="out of range"):
        evaluate_anchors(TRI_V, TRI_F, [1], [[1.0, 0.0, 0.0]])
    assert isinstance(snap_all(bvh, np.zeros((0, 3))), list)


def test_anchor_is_immutable() -> None:
    a = snap_to_surface(build_bvh(TRI_V, TRI_F), [1.0, 1.0, 1.0])
    assert isinstance(a, Anchor)
    with pytest.raises(AttributeError):
        a.face_id = 1  # type: ignore[misc]
