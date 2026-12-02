"""UT-FN-KOP-06 / PT-FN-KOP-06: positive closure and base, positive.close_base (ALG-24, ALG-25;
TSK-KOP-06-K).

Completion criterion: open phantoms with varied boundaries yield valid closed solids; the base
plane is within e = 0.011 mm of its configured position; head-side vertices are bit-identical
to the input. Plus one negative test per error code, ALG-25 polygon cases, and invariants.
"""

from fractions import Fraction
import math
from pathlib import Path
import random
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import (
    FaceTag,
    Frame,
    KernelContractError,
    MeshArrays,
    OpStatus,
    decode_mesh,
    encode_mesh,
    run,
)
from jude_kernel.core.registry import REGISTRY
from jude_kernel.core.tolerances import GEOMETRIC_E_MM
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate import validate_solid
from jude_kernel.k06_ops import close_base, triangulate_polygon
from jude_kernel.k06_ops.base_closure import NOT_SIMPLE, SIMPLE, _simple_polygon
from jude_kernel.k08_replay import validate_params
from jude_kernel.ops.positive_close_base import POSITIVE_CLOSE_BASE
from jude_kernel.shared.predicates import orient2d

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
BUDGET = 10_000_000  # self-intersection work budget for the tests; deployments set their own
DOWN = [0.0, 0.0, -1.0]  # base normal: away from the head (+z superior)
DIGEST = "sha256:" + "0" * 64


def t2(name: str) -> MeshArrays:
    data = (FIXTURES / "T2" / name / "mesh.stl").read_bytes()
    fmt = detect_bytes(data).format
    assert fmt is not None
    soup = parse_stl(data, fmt, max_faces=10**6).soup
    assert soup is not None
    mesh = from_soup(soup, max_faces=10**6).mesh
    assert mesh is not None
    return MeshArrays.create(mesh.V, mesh.F, frame=Frame.F_ANAT)


def anat(v: Any, f: Any) -> MeshArrays:
    return MeshArrays.create(np.asarray(v, np.float64), np.asarray(f), frame=Frame.F_ANAT)


def close(mesh: MeshArrays, z: float, e: float = 0.0, normal: Any = DOWN) -> Any:
    return close_base(mesh, base_point=[0.0, 0.0, z], base_normal=normal, extension_mm=e,
                      max_pairs=BUDGET)  # fmt: skip


def distances(v: NDArray[np.float64], z: float, normal: Any = DOWN) -> NDArray[np.float64]:
    n = np.asarray(normal, float) / np.linalg.norm(normal)
    out: NDArray[np.float64] = (v - np.array([0.0, 0.0, z])) @ n  # blas-ok: test-side only
    return out


# --- completion criterion ------------------------------------------------------------------------

CASES = [  # (T2 fixture, base plane z, normal) - planes above each rim so the cut is clean
    ("cap_planar_z-20", -10.0, DOWN),
    ("cap_planar_z-20", 25.0, DOWN),
    ("cap_wavy", -10.0, DOWN),
    ("cap_tilted_15deg", 15.0, DOWN),
    ("cap_planar_z-20", 20.0, [0.2, -0.1, -1.0]),  # a tilted base plane
]


@pytest.mark.parametrize(("name", "z", "normal"), CASES)
@pytest.mark.parametrize("e", [0.0, 7.5])
def test_completion_criterion_open_phantoms_become_valid_solids(
    name: str, z: float, normal: list[float], e: float
) -> None:
    mesh = t2(name)
    out = close(mesh, z, e, normal)
    assert out.reason_code is None, out.report
    solid = out.mesh
    assert solid is not None and solid.frame is Frame.F_ANAT and not solid.display_only
    assert validate_solid(solid.V, solid.F, max_pairs=BUDGET).passed
    assert out.report["validity"]["passed"] is True and out.report["flipped"] is False

    # head-side vertices bit-identical, in input order, at the front of V
    d = distances(mesh.V, z, normal)
    used = np.zeros(mesh.n_vertices, bool)
    used[mesh.F[(d[mesh.F] < 0).any(axis=1)].reshape(-1)] = True
    kept = np.flatnonzero(used & (d < 0))
    assert solid.V[: kept.size].tobytes() == mesh.V[kept].tobytes()

    # base plane within e = 0.011 mm (DEC-025): cut vertices on Π, top ring at distance e
    k = out.report["contour_vertices"]
    cut = solid.V[kept.size :]
    dist = distances(cut, z, normal)
    if e == 0.0:
        assert np.max(np.abs(dist)) <= GEOMETRIC_E_MM
    else:
        top = dist[-k:]
        assert np.max(np.abs(top - e)) <= GEOMETRIC_E_MM
        assert np.max(np.abs(dist[:-k])) <= GEOMETRIC_E_MM

    # face tags: every input face wholly on the head side is kept as SCAN, in order
    tags = solid.face_tags
    assert tags is not None
    whole = int(np.sum((d[mesh.F] < 0).all(axis=1)))
    counts = out.report["faces"]
    assert counts["scan"] == whole == int(np.sum(tags == FaceTag.SCAN))
    assert counts["cap"] == k - 2 and counts["wall"] == (2 * k if e > 0 else 0)
    assert sum(counts.values()) == solid.n_faces


def test_hemisphere_volume_is_analytic_and_the_prism_adds_area_times_e() -> None:
    v, f = icosphere(5, 75.0)
    sphere = anat(v, f)
    flat = close(sphere, 0.0)
    assert flat.mesh is not None
    hemi = 2.0 / 3.0 * math.pi * 75.0**3
    assert abs(flat.report["volume_mm3"] / hemi - 1.0) < 2e-3  # facet error at subdivision 5
    # the cap is planar at z = 0: its exact area from the contour, by the shoelace formula
    m = flat.mesh
    tags = m.face_tags
    assert tags is not None
    cap = m.F[tags == FaceTag.CAP]
    area = Fraction(0)
    for a, b, c in cap.tolist():
        (ax, ay), (bx, by), (cx, cy) = ((Fraction(m.V[i, 0]), Fraction(m.V[i, 1]))
                                        for i in (a, b, c))  # fmt: skip
        area += ((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
    tall = close(sphere, 0.0, 12.0)
    assert tall.mesh is not None
    added = tall.report["volume_mm3"] - flat.report["volume_mm3"]
    assert abs(added - abs(float(area)) * 12.0) <= 1e-9 * hemi


def test_plane_through_a_vertex_uses_that_vertex() -> None:
    v, f = icosphere(3, 75.0)
    w = int(np.argmin(np.abs(v[:, 2] - 20.0)))  # the vertex nearest z = 20
    z = float(v[w, 2])
    out = close_base(anat(v, f), base_point=v[w], base_normal=DOWN, extension_mm=0.0,
                     max_pairs=BUDGET)  # fmt: skip
    assert out.mesh is not None and out.report["validity"]["passed"]
    rows = np.flatnonzero((out.mesh.V == v[w]).all(axis=1))
    assert rows.size == 1  # one cut vertex, the input vertex bitwise
    assert np.max(np.abs(distances(out.mesh.V[rows], z))) == 0


def test_inward_scan_is_flipped_and_recorded() -> None:
    mesh = t2("cap_planar_z-20")
    inward = anat(mesh.V, mesh.F[:, ::-1])
    out = close(inward, -10.0, 5.0)
    assert out.mesh is not None and out.report["flipped"] is True
    straight = close(mesh, -10.0, 5.0)
    assert out.report["volume_mm3"] == straight.report["volume_mm3"] > 0


def test_deterministic_bytes() -> None:
    mesh = t2("cap_wavy")
    runs = {encode_mesh(close(mesh, -10.0, 3.0).mesh) for _ in range(3)}
    assert len(runs) == 1


# --- one negative test per error code ------------------------------------------------------------


def test_hole_above_the_plane_is_open_boundary() -> None:
    out = close(t2("cap_with_top_hole"), -10.0)
    assert (out.mesh, out.reason_code) == (None, "OP_REJECTED_OPEN_BOUNDARY")
    loops = out.report["loops"]
    assert [lp["on_plane"] for lp in loops] == [True, False]  # the hole is listed


def test_plane_below_the_rim_is_open_boundary() -> None:
    out = close(t2("cap_planar_z-20"), -30.0)  # Π misses the scan: its rim stays open
    assert out.reason_code == "OP_REJECTED_OPEN_BOUNDARY"


def fan(rim: list[tuple[float, float]], apex: tuple[float, float, float] = (0.0, 0.0, 5.0)
        ) -> MeshArrays:  # fmt: skip
    """An open fan over a rim polygon on z = 0, apex above (outward for a CCW rim)."""
    v = [[x, y, 0.0] for x, y in rim] + [list(apex)]
    k = len(rim)
    f = [[i, (i + 1) % k, k] for i in range(k)]
    return anat(v, f)


def test_two_contours_on_the_plane() -> None:
    sq = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]
    a, b = fan(sq), fan([(x + 5.0, y) for x, y in sq], (5.0, 0.0, 5.0))
    two = anat(np.concatenate([a.V, b.V]), np.concatenate([a.F, b.F + a.n_vertices]))
    out = close(two, 0.0)
    assert out.reason_code == "OP_REJECTED_MULTIPLE_CONTOURS" and len(out.report["loops"]) == 2


def test_self_crossing_contour_is_not_simple() -> None:
    bowtie = [(-2.0, -1.0), (2.0, 1.0), (2.0, -1.0), (-2.0, 1.0)]
    out = close(fan(bowtie), 0.0)
    assert out.reason_code == "OP_REJECTED_NON_SIMPLE_CONTOUR"


def test_invalid_result_is_rejected_with_its_validity_report() -> None:
    m = decode_mesh((FIXTURES / "T3" / "flipped_faces" / "mesh.jarr").read_bytes())
    out = close(anat(m.V, m.F), -60.0)  # flipped faces are kept: winding inconsistent
    assert (out.mesh, out.reason_code) == (None, "VALIDITY_FAILED")
    failed = [c["id"] for c in out.report["validity"]["checks"] if not c["passed"]]
    assert failed == ["C5"]


def test_no_contour_and_empty() -> None:
    v, f = icosphere(2, 75.0)
    sphere = anat(v, f)
    assert close(sphere, -100.0).reason_code == "OP_REJECTED_NO_CONTOUR"  # all kept, no cut
    assert close(sphere, 100.0).reason_code == "OP_REJECTED_NO_CONTOUR"  # nothing kept
    empty = anat(np.zeros((0, 3)), np.zeros((0, 3), np.int64))
    assert close(empty, 0.0).reason_code == "OP_REJECTED_EMPTY"


def test_concave_contour_closes() -> None:
    comb = [(0.0, 0.0), (6.0, 0.0), (6.0, 3.0), (5.0, 3.0), (5.0, 1.0), (4.0, 1.0), (4.0, 3.0),
            (2.0, 3.0), (2.0, 1.0), (1.0, 1.0), (1.0, 3.0), (0.0, 3.0)]  # fmt: skip
    out = close(fan(comb, (3.0, 1.5, 4.0)), 0.0, 2.0)
    assert out.mesh is not None, out.report
    assert out.report["faces"]["cap"] == len(comb) - 2


def test_contract() -> None:
    mesh = t2("cap_planar_z-20")
    with pytest.raises(KernelContractError):
        close(mesh, 0.0, normal=[0.0, 0.0, 0.0])
    with pytest.raises(KernelContractError):
        close(mesh, 0.0, e=-1.0)
    with pytest.raises(KernelContractError):
        close_base(mesh, base_point=[0, 0], base_normal=DOWN, extension_mm=0.0, max_pairs=10)
    with pytest.raises(KernelContractError):
        close_base(mesh, base_point=[0, 0, 0], base_normal=DOWN, extension_mm=0.0, max_pairs=0)
    with pytest.raises(KernelContractError):
        close(MeshArrays.create(mesh.V, mesh.F, frame=Frame.F_SCAN), 0.0)  # F_anat only
    with pytest.raises(KernelContractError):
        close(MeshArrays.create(mesh.V, mesh.F, frame=Frame.F_ANAT, display_only=True), 0.0)


def test_registered_op_through_the_runner() -> None:
    mesh = t2("cap_planar_z-20")
    params = {"base_point": [0.0, 0.0, -10.0], "base_normal": DOWN, "extension_mm": 4,
              "max_pairs": BUDGET}  # fmt: skip
    ok = run(REGISTRY, POSITIVE_CLOSE_BASE, 1, {"mesh": mesh}, params,
             validate=validate_params, image_digest=DIGEST)  # fmt: skip
    assert ok.status is OpStatus.OK and ok.outputs["mesh"].face_tags is not None
    for missing in params:
        partial = {k: v for k, v in params.items() if k != missing}
        r = run(REGISTRY, POSITIVE_CLOSE_BASE, 1, {"mesh": mesh}, partial,
                validate=validate_params, image_digest=DIGEST)  # fmt: skip
        assert (r.status, r.reason_code) == (OpStatus.REJECTED, "PARAM_NOT_SET")  # DEC-029
    hole = run(REGISTRY, POSITIVE_CLOSE_BASE, 1, {"mesh": t2("cap_with_top_hole")}, params,
               validate=validate_params, image_digest=DIGEST)  # fmt: skip
    assert (hole.status, hole.reason_code) == (OpStatus.REJECTED, "OP_REJECTED_OPEN_BOUNDARY")
    assert dict(hole.outputs) == {} and hole.report["loops"]


# --- ALG-25 polygons -----------------------------------------------------------------------------


def spiral(turns: int = 3, steps: int = 24) -> list[tuple[float, float]]:
    out = []
    for i in range(turns * steps):
        a = 2 * math.pi * i / steps
        r = 10.0 + 4.0 * i / steps
        out.append((r * math.cos(a), r * math.sin(a)))
    inner = []
    for i in range(turns * steps - 1, -1, -1):
        a = 2 * math.pi * i / steps
        r = 8.0 + 4.0 * i / steps
        inner.append((r * math.cos(a), r * math.sin(a)))
    return out + inner


POLYGONS = {
    "triangle": [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)],
    "convex": [(math.cos(2 * math.pi * i / 9), math.sin(2 * math.pi * i / 9)) for i in range(9)],
    "concave": [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (2.0, 1.0), (0.0, 4.0)],
    "comb": [
        (0.0, 0.0),
        (6.0, 0.0),
        (6.0, 3.0),
        (5.0, 3.0),
        (5.0, 1.0),
        (4.0, 1.0),
        (4.0, 3.0),
        (2.0, 3.0),
        (2.0, 1.0),
        (1.0, 1.0),
        (1.0, 3.0),
        (0.0, 3.0),
    ],
    "collinear_run": [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0), (3.0, 2.0), (0.0, 2.0)],
    "spiral": spiral(),
}


def exact_area(pts: list[tuple[float, float]]) -> Fraction:
    q = [(Fraction(x), Fraction(y)) for x, y in pts]
    return sum((q[i][0] * q[(i + 1) % len(q)][1] - q[(i + 1) % len(q)][0] * q[i][1]
                for i in range(len(q))), Fraction(0)) / 2  # fmt: skip


@pytest.mark.parametrize("name", sorted(POLYGONS))
@pytest.mark.parametrize("reverse", [False, True])
def test_ear_clipping_covers_the_polygon_exactly(name: str, reverse: bool) -> None:
    pts = POLYGONS[name][::-1] if reverse else POLYGONS[name]
    x, y = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
    assert _simple_polygon(x, y) == SIMPLE
    tris = triangulate_polygon(x, y)
    k = len(pts)
    assert tris.shape == (k - 2, 3)  # no Steiner points
    signs = orient2d(np.stack([x[tris[:, 0]], y[tris[:, 0]]], 1),
                     np.stack([x[tris[:, 1]], y[tris[:, 1]]], 1),
                     np.stack([x[tris[:, 2]], y[tris[:, 2]]], 1))  # fmt: skip
    want = 1 if exact_area(pts) > 0 else -1  # wound like the polygon
    assert set(signs.tolist()) == {want}
    total = sum((exact_area([pts[a], pts[b], pts[c]]) for a, b, c in tris.tolist()), Fraction(0))
    assert total == exact_area(pts)  # union = polygon (exact rational area)
    edges: dict[tuple[int, int], int] = {}
    for row in tris.tolist():
        for a, b in zip(row, row[1:] + row[:1], strict=True):
            edges[(a, b)] = edges.get((a, b), 0) + 1
    for i in range(k):  # each polygon side once, in the polygon's direction
        assert edges.get((i, (i + 1) % k)) == 1 and (i + 1 - 0) % k != i


NON_SIMPLE = {
    "bowtie": [(0.0, 0.0), (2.0, 2.0), (2.0, 0.0), (0.0, 2.0)],
    "touching_vertex": [(0.0, 0.0), (4.0, 0.0), (2.0, 2.0), (4.0, 4.0), (0.0, 4.0), (2.0, 2.0)],
    "vertex_on_edge": [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (2.0, 0.0), (0.0, 4.0)],
    "duplicate_point": [(0.0, 0.0), (1.0, 0.0), (1.0, 0.0), (0.0, 1.0)],
    "fold_back": [(0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (1.0, 1.0)],
    "two_points": [(0.0, 0.0), (1.0, 0.0)],
    "flat": [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)],
}


@pytest.mark.parametrize("name", sorted(NON_SIMPLE))
def test_non_simple_polygons_are_found(name: str) -> None:
    pts = NON_SIMPLE[name]
    x, y = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
    assert _simple_polygon(x, y) == NOT_SIMPLE


# --- invariants ----------------------------------------------------------------------------------

CAP = t2("cap_planar_z-20")
# planes on the z = 0 vertex row or visibly away from it (see the known limit in close_base)
PLANES = st.floats(-15.0, 50.0).filter(lambda z: z == 0.0 or abs(z) >= 1e-9)


@settings(max_examples=12, deadline=None)
@given(PLANES, st.just(0.0) | st.floats(1e-3, 20.0), st.integers(0, 2**32 - 1))
def test_property_any_clean_plane_gives_a_valid_solid(z: float, e: float, seed: int) -> None:
    order = list(range(CAP.n_faces))
    random.Random(seed).shuffle(order)  # noqa: S311 - a test permutation, not security
    shuffled = anat(CAP.V, CAP.F[order])
    out = close(shuffled, z, e)
    assert out.mesh is not None, out.reason_code
    assert out.report["validity"]["passed"]
    base = close(CAP, z, e)
    assert out.report["volume_mm3"] == pytest.approx(base.report["volume_mm3"], rel=1e-12)
    assert out.report["faces"] == base.report["faces"]


@settings(max_examples=10, deadline=None)
@given(st.integers(-4, 4), st.tuples(*(st.integers(-200, 200),) * 3))
def test_property_exact_translation_and_scale_commute(exp: int, shift: tuple[int, int, int]
                                                      ) -> None:  # fmt: skip
    """Power-of-two scale and integer shift are exact: the closed solid moves with them."""
    s, t = 2.0**exp, np.array(shift, dtype=np.float64)
    moved = anat(CAP.V * s + t, CAP.F)
    point = np.array([0.0, 0.0, -10.0]) * s + t
    out = close_base(moved, base_point=point, base_normal=DOWN, extension_mm=4.0 * s,
                     max_pairs=BUDGET)  # fmt: skip
    ref = close(CAP, -10.0, 4.0)
    assert out.mesh is not None and ref.mesh is not None
    assert np.array_equal(out.mesh.F, ref.mesh.F)
    n_kept = ref.mesh.n_vertices - 2 * ref.report["contour_vertices"]
    assert np.array_equal(out.mesh.V[:n_kept], ref.mesh.V[:n_kept] * s + t)


@pytest.mark.parametrize("z", [0.0, 5e-324, 1e-9, -1e-9])
def test_plane_on_or_near_a_vertex_row_closes(z: float) -> None:
    """Π on the z = 0 vertex row (or one subnormal above, where every cut point rounds to the
    vertex itself): bit-identical cut points are one vertex, so the contour stays simple."""
    v, f = icosphere(3, 75.0)
    assert np.any(v[:, 2] == 0.0)  # the premise: vertices on z = 0
    out = close(anat(v, f), z, 2.0)
    assert out.mesh is not None, out.reason_code
    assert out.report["validity"]["passed"]
    cut = out.mesh.V[out.mesh.n_vertices - 2 * out.report["contour_vertices"] :]
    assert np.unique(cut, axis=0).shape[0] == cut.shape[0]  # no duplicate positions


@pytest.mark.parametrize("z", [1.16114326282284e-230, -1.0e-300])
def test_plane_within_rounding_of_vertices_is_refused_safely(z: float) -> None:
    """The known limit (found by the property test): cut points an ulp apart make a zig-zag
    contour; the exact test refuses it instead of building a torn base."""
    v, f = icosphere(3, 75.0)
    out = close(anat(v, f), z, 2.0)
    assert (out.mesh, out.reason_code) == (None, "OP_REJECTED_NON_SIMPLE_CONTOUR")


def test_extension_below_float_resolution_is_refused_safely() -> None:
    """Found by the property test: e = 1e-24 mm leaves the top ring on the contour."""
    out = close(CAP, 1.0, 1.4522832892977885e-24)
    assert (out.mesh, out.reason_code) == (None, "VALIDITY_FAILED")
