"""UT-FN-KOP-02 / PT-FN-KOP-02: fill selected holes, ``cleanup.fill_holes`` (ALG-16, ALG-22,
ALG-50; TSK-KOP-02-K; IDR-25).

Completion criterion (VER-08 holed meshes): every selected loop within the perimeter limit is
closed, larger ones are left untouched, and the synthetic flag is set on the new faces only.
ALG-16: a planar hole gives a planar patch whose triangles follow the boundary density; the
triangulation is the minimum-weight one (checked against brute force); faces outside the
patch are bit-identical, loop vertices fixed, and the loop count drops by the loops filled.
ALG-22: op-list replay equality; disabling the op gives the original hash. ALG-50: a patch
through other geometry is rejected and returns no geometry. OP_REJECTED_LOOP_TOO_LARGE.
"""

import math
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import FaceTag, Frame, KernelContractError, MeshArrays, decode_mesh
from jude_kernel.core.registry import REGISTRY
from jude_kernel.core.result import OpStatus
from jude_kernel.core.runner import run
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate.topology import edge_topology
from jude_kernel.k02_validate.winding import orientation
from jude_kernel.k03_frames.transform import RigidTransform
from jude_kernel.k06_ops import remove_faces
from jude_kernel.k06_ops.hole_fill import (
    LOOP_TOO_LARGE,
    SKIPPED_PERIMETER,
    _deviation,
    _normal,
    fill_holes,
    triangulate_loop,
)
from jude_kernel.k08_replay.geometry_hash import mesh_geometry_sha256
from jude_kernel.k08_replay.op_params import validate_params
from jude_kernel.k08_replay.replay import LoggedOp, replay

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
DIGEST = "sha256:" + "f" * 64
BUDGET = 10**7
OP = "cleanup.fill_holes"


def sphere(frame: Frame = Frame.F_SCAN) -> MeshArrays:
    data = (FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return MeshArrays.create(mesh.V, mesh.F, frame=frame)


def ring(mesh: MeshArrays, centre: int, k: int) -> list[int]:
    """Faces within k face-rings of a vertex (k = 1: its one-ring)."""
    verts = {centre}
    faces: set[int] = set()
    for _ in range(k):
        hit = np.flatnonzero(np.isin(mesh.F, list(verts)).any(axis=1))
        faces |= set(hit.tolist())
        verts |= set(mesh.F[hit].reshape(-1).tolist())
    return sorted(faces)


def holed(k_small: int = 1, k_large: int = 3) -> MeshArrays:
    """The s4 sphere with a small hole at the north pole and a larger one at the south pole."""
    mesh = sphere()
    north, south = int(np.argmax(mesh.V[:, 2])), int(np.argmin(mesh.V[:, 2]))
    out = remove_faces(mesh, sorted(set(ring(mesh, north, k_small)) |
                                    set(ring(mesh, south, k_large)))).mesh  # fmt: skip
    assert out is not None
    return out


def fill(mesh: MeshArrays, ids: list[int], *, limit: float = 1e3, n_max: int = 500,
         refine: bool = True, fair: bool = True) -> Any:  # fmt: skip
    return fill_holes(mesh, loop_ids=ids, max_perimeter_mm=limit, max_loop_vertices=n_max,
                      refine=refine, fair=fair, max_pairs=BUDGET)  # fmt: skip


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_loops_within_limit_closed_larger_untouched_synthetic_only() -> None:
    mesh = holed()
    loops = edge_topology(mesh.V, mesh.F).loops
    assert len(loops) == 2 and loops[0].perimeter_mm > loops[1].perimeter_mm  # sorted, desc
    limit = (loops[0].perimeter_mm + loops[1].perimeter_mm) / 2
    r = fill(mesh, [0, 1], limit=limit)
    assert r.reason_code is None and r.mesh is not None
    by_id = {e["loop_id"]: e for e in r.report["loops"]}
    assert by_id[0]["status"] == SKIPPED_PERIMETER and by_id[1]["status"] == "filled"
    out = r.mesh
    m, n = mesh.n_faces, mesh.n_vertices
    assert np.array_equal(out.F[:m], mesh.F) and np.array_equal(out.V[:n], mesh.V)  # untouched
    tags = out.face_tags
    assert tags is not None
    assert not np.any(tags[:m] & FaceTag.SYNTHETIC)  # existing faces: no flag
    assert np.all(tags[m:] == FaceTag.SYNTHETIC) and tags[m:].size == r.report["synthetic_faces"]
    after = edge_topology(out.V, out.F).loops
    assert len(after) == 1 and after[0].perimeter_mm == loops[0].perimeter_mm  # the large one


def test_t3_one_ring_hole_closes_to_a_sphere() -> None:
    fx = decode_mesh((FIXTURES / "T3" / "hole_one_ring" / "mesh.jarr").read_bytes())
    mesh = MeshArrays.create(fx.V, fx.F, frame=Frame.F_SCAN)
    topo = edge_topology(mesh.V, mesh.F)
    assert len(topo.loops) == 1 and len(topo.loops[0].vertices) == 6  # the T3 truth
    for refine, fair in ((False, False), (True, False), (True, True)):
        r = fill(mesh, [0], refine=refine, fair=fair)
        assert r.mesh is not None, r.report
        closed = edge_topology(r.mesh.V, r.mesh.F)
        assert (closed.boundary_edges, closed.euler_characteristic) == (0, 2)
        assert orientation(r.mesh.V, r.mesh.F).inconsistent_edges == 0


# --- ALG-16 ---------------------------------------------------------------------------------------


def grid_with_hole(n: int = 12) -> MeshArrays:
    xs = np.arange(n + 1, dtype=np.float64)
    v = np.array([[x, y, 0.0] for y in xs for x in xs])
    f = []
    for y in range(n):
        for x in range(n):
            a = y * (n + 1) + x
            f += [[a, a + 1, a + n + 2], [a, a + n + 2, a + n + 1]]
    mesh = MeshArrays.create(v, np.array(f), frame=Frame.F_SCAN)
    centre = (n // 2) * (n + 1) + n // 2
    out = remove_faces(mesh, ring(mesh, centre, 3)).mesh
    assert out is not None
    return out


def test_planar_hole_gives_a_planar_patch_at_boundary_density() -> None:
    mesh = grid_with_hole()
    loops = edge_topology(mesh.V, mesh.F).loops
    inner = min(range(len(loops)), key=lambda i: loops[i].perimeter_mm)  # not the outer rim
    r = fill(mesh, [loops[inner].id])
    assert r.mesh is not None
    patch = r.mesh.F[mesh.n_faces :]
    assert np.all(r.mesh.V[patch][:, :, 2] == 0.0)  # exactly planar
    assert r.report["loops"][0]["patch_vertices"] > 0  # refinement added interior vertices
    edges = np.linalg.norm(r.mesh.V[patch] - r.mesh.V[np.roll(patch, -1, axis=1)], axis=2)
    boundary = loops[inner].perimeter_mm / len(loops[inner].vertices)
    assert 0.5 * boundary <= float(edges.mean()) <= 2.0 * boundary  # follows the density
    assert float(edges.max()) <= 3.0 * boundary


def weight(p: NDArray[np.float64], outside: NDArray[np.float64],
           tris: list[tuple[int, int, int]]) -> tuple[float, float]:  # fmt: skip
    """Liepa weight of a full triangulation: (max dihedral deviation, total area)."""
    n = p.shape[0]
    half: dict[tuple[int, int], Any] = {}
    for k, m, i in tris:  # wound (k, m, i)
        nrm = _normal(p[k], p[m], p[i])
        for a, b in ((k, m), (m, i), (i, k)):
            half[(a, b)] = nrm
    worst, area = 0.0, 0.0
    for (a, b), nrm in half.items():
        other = half.get((b, a))
        if other is None:  # a loop edge: the existing face is on the other side
            j = a if (a + 1) % n == b else b
            other = outside[j]
        worst = max(worst, _deviation(nrm, other))
    for k, m, i in tris:
        area += 0.5 * float(np.linalg.norm(np.cross(p[m] - p[k], p[i] - p[k])))
    return worst, area


def all_triangulations(i: int, k: int) -> list[list[tuple[int, int, int]]]:
    if k - i < 2:
        return [[]]
    out = []
    for m in range(i + 1, k):
        for left in all_triangulations(i, m):
            for right in all_triangulations(m, k):
                out.append([*left, *right, (k, m, i)])
    return out


@pytest.mark.parametrize("seed", range(12))
def test_triangulation_is_the_minimum_weight_one(seed: int) -> None:
    n = 4 + seed % 4  # 4..7 loop vertices: up to 42 triangulations
    angle = np.linspace(0, 2 * np.pi, n, endpoint=False) + 0.1 * seed
    z = np.sin(3 * angle + seed) * (0.3 + 0.05 * seed)  # a non-planar (saddle-like) loop
    p = np.stack([np.cos(angle) * (1 + 0.1 * np.cos(seed * angle)), np.sin(angle), z], axis=1)
    outside = np.array([np.cross(p[(j + 1) % n] - p[j], -p[j] * 0.5 - p[j] + [0, 0, -1.0])
                        for j in range(n)])  # fmt: skip
    chosen = [tuple(t) for t in triangulate_loop(p, outside).tolist()]
    best = min(weight(p, outside, t) for t in all_triangulations(0, n - 1))
    got = weight(p, outside, chosen)
    assert got[0] == pytest.approx(best[0], abs=1e-12) and got[1] == pytest.approx(
        best[1], rel=1e-12
    )


def umbrella_residual(mesh: MeshArrays, n_old: int, m_old: int) -> float:
    """Largest ‖mean(neighbours) - v‖ over the patch's interior (new) vertices."""
    nbrs: dict[int, set[int]] = {}
    for a, b, c in mesh.F[m_old:].tolist():
        for v, others in ((a, (b, c)), (b, (a, c)), (c, (a, b))):
            nbrs.setdefault(v, set()).update(others)
    worst = 0.0
    for v in range(n_old, mesh.n_vertices):
        mean = mesh.V[sorted(nbrs[v])].mean(axis=0)
        worst = max(worst, float(np.abs(mean - mesh.V[v]).max()))
    return worst


def test_fairing_puts_each_interior_vertex_at_its_neighbours_mean() -> None:
    from jude_kernel.core.tolerances import FILE_FIDELITY_MM

    mesh = holed(1, 3)
    faired = fill(mesh, [0], fair=True).mesh
    plain = fill(mesh, [0], fair=False).mesh
    assert faired is not None and plain is not None
    assert faired.n_vertices == plain.n_vertices > mesh.n_vertices  # same refinement
    n, m = mesh.n_vertices, mesh.n_faces
    assert umbrella_residual(faired, n, m) <= 2 * FILE_FIDELITY_MM  # CG stop, per axis
    assert umbrella_residual(plain, n, m) > 10 * FILE_FIDELITY_MM  # not without fairing


def test_patch_fills_are_deterministic() -> None:
    mesh = holed(1, 2)
    first = fill(mesh, [0, 1])
    assert first.mesh is not None
    sha = mesh_geometry_sha256(first.mesh)
    assert all(mesh_geometry_sha256(fill(mesh, [0, 1]).mesh) == sha for _ in range(20))


# --- refusals ------------------------------------------------------------------------------------


def test_a_loop_over_n_max_rejects_the_op() -> None:
    mesh = holed()
    loops = edge_topology(mesh.V, mesh.F).loops
    n = len(loops[1].vertices)
    r = fill(mesh, [1], n_max=n - 1)
    assert (r.mesh, r.reason_code) == (None, LOOP_TOO_LARGE)
    assert r.report["n_vertices"] == n and r.report["max_loop_vertices"] == n - 1
    assert fill(mesh, [1], n_max=n).mesh is not None  # at the cap: allowed


@pytest.mark.parametrize(
    ("ids", "pointer", "problem"),
    [([], "/loop_ids", "empty"), ([2], "/loop_ids/0", "no boundary loop 2"),
     ([1, 0], "/loop_ids/1", "not strictly increasing"), ([1.0], "/loop_ids/0", "not an integer")],
)  # fmt: skip
def test_bad_loop_ids_are_param_invalid(ids: list[Any], pointer: str, problem: str) -> None:
    r = fill(holed(), ids)
    assert (r.mesh, r.reason_code) == (None, "PARAM_INVALID")
    assert r.report == {"pointer": pointer, "problem": problem}


@pytest.mark.parametrize(
    ("kw", "match"),
    [({"max_perimeter_mm": 0.0}, "max_perimeter_mm"), ({"max_perimeter_mm": math.inf},
     "max_perimeter_mm"), ({"max_loop_vertices": 2}, "max_loop_vertices"),
     ({"max_pairs": 0}, "max_pairs")],
)  # fmt: skip
def test_limits_have_no_default(kw: dict[str, Any], match: str) -> None:
    args = {"loop_ids": [1], "max_perimeter_mm": 1e3, "max_loop_vertices": 100, "refine": True,
            "fair": False, "max_pairs": BUDGET, **kw}  # fmt: skip
    with pytest.raises(KernelContractError, match=match):
        fill_holes(holed(), **args)


def test_a_patch_through_other_geometry_is_rejected() -> None:
    """ALG-50 / TC-SAF-09: a spike through the hole would cross the patch."""
    mesh = holed(2, 1)
    loops = edge_topology(mesh.V, mesh.F).loops
    north = np.array(loops[0].centroid)
    n = mesh.n_vertices
    spike_v = np.array([north * 0.9 + [3, 0, 0], north * 0.9 + [-3, 0, 0], north * 1.2])
    faces = np.vstack([mesh.F, [[n, n + 1, n + 2]]])
    spiked = MeshArrays.create(np.vstack([mesh.V, spike_v]), faces, frame=Frame.F_SCAN)
    r = fill(spiked, [0], refine=False, fair=False)
    assert r.mesh is None and r.reason_code == "SELF_INTERSECTION_CREATED"
    assert r.report["guard"]["passed"] is False


# --- registered op: runner and replay ------------------------------------------------------------


def params(ids: list[int]) -> dict[str, Any]:
    return {"loop_ids": ids, "max_perimeter_mm": 1e3, "max_loop_vertices": 500, "refine": True,
            "fair": True, "max_pairs": BUDGET}  # fmt: skip


def test_registered_op_through_the_runner() -> None:
    mesh = holed()
    ok = run(REGISTRY, OP, 1, {"mesh": mesh}, params([0, 1]), validate=validate_params,
             image_digest=DIGEST)  # fmt: skip
    assert ok.status is OpStatus.OK and ok.report["synthetic_faces"] > 0
    for missing in params([0]):
        partial = {k: v for k, v in params([0]).items() if k != missing}
        r = run(REGISTRY, OP, 1, {"mesh": mesh}, partial, validate=validate_params,
                image_digest=DIGEST)  # fmt: skip
        assert (r.status, r.reason_code) == (OpStatus.REJECTED, "PARAM_NOT_SET")  # DEC-029


def test_op_list_replay_is_equal_and_disabling_gives_the_original_hash() -> None:
    original = sphere(Frame.F_FILE)
    north = int(np.argmax(original.V[:, 2]))
    ops = [LoggedOp("cleanup.remove_faces", 1, {"face_ids": ring(original, north, 1)}),
           LoggedOp(OP, 1, params([0]))]  # fmt: skip
    sha = mesh_geometry_sha256(original)
    frame = RigidTransform.create(np.eye(4), from_frame=Frame.F_SCAN, to_frame=Frame.F_ANAT)

    def go(cleanup: list[LoggedOp]) -> Any:
        return replay(REGISTRY, original_sha=sha, blobs={sha: original},
                      unit_op=LoggedOp("units.to_mm", 1, {"unit": "mm"}), cleanup_ops=cleanup,
                      frame=frame, design_ops=[], closure=None, cache={},
                      image_digest=DIGEST)  # fmt: skip

    a, b = go(ops), go(ops)
    assert a.status is OpStatus.OK and a.scan_prepared_sha == b.scan_prepared_sha
    off = [LoggedOp(o.type, o.op_version, o.params, enabled=False) for o in ops]
    assert go(off).scan_prepared_sha == sha
