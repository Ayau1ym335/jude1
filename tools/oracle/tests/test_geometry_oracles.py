"""CI-FN-OPS-07 / UT-FN-OPS-07: geometry oracle tests (ADR-011, IDR-16; TSK-OPS-07-C).

The kernel's own algorithms are cross-checked against independent implementations. These
run in the nightly ``oracle`` stage only (``uv run --group oracle``). The oracles are never
shipped: CGAL and PyMeshLab are GPL, trimesh is MIT and oracle-only (IDR-16).

Completion criterion: counts equal; distances within 1e-6 mm on identical meshes.

| kernel function | oracle |
|---|---|
| FN-KVL-05 self-intersecting pairs | CGAL PMP ``self_intersections`` |
| FN-KVL-01 boundary edges, holes, non-manifold elements | PyMeshLab topological measures |
| FN-KVL-01 boundary loop lengths | trimesh ``outline`` |
| FN-KMS-01 section perimeters | trimesh ``intersections.mesh_plane`` |
| BVH closest-point distances | trimesh ``proximity.closest_point`` |
| one-sided Hausdorff, vertices of A to surface of B | PyMeshLab ``get_hausdorff_distance`` |

**Where an oracle cannot represent a fixture,** it is not compared, and the reason is asserted
rather than skipped silently:
- **CGAL.** Polyhedron_3 holds only manifold, consistently oriented meshes.
  ``polygon_soup_to_polygon_mesh`` drops faces of duplicate faces, non-manifold edges and
  vertices, and inconsistent orientation. The test checks that faces were dropped exactly
  for those fixtures, and compares every other one.
- **PyMeshLab.** ``non_two_manifold_edges`` counts something other than edges with more than
  two faces (3 for a single fin edge), and ``number_holes`` is -1 where holes are undefined.
  So non-manifold edges are compared as present or absent, with the exact count taken from
  trimesh's edge grouping. Holes are compared wherever MeshLab defines them.
"""

import math
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
import pytest

CGAL_PMP = pytest.importorskip("CGAL.CGAL_Polygon_mesh_processing")
pymeshlab = pytest.importorskip("pymeshlab")
trimesh = pytest.importorskip("trimesh")

from CGAL.CGAL_Kernel import Point_3  # noqa: E402
from CGAL.CGAL_Polyhedron_3 import Polyhedron_3  # noqa: E402

from jude_kernel.core import decode_mesh  # noqa: E402
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl  # noqa: E402
from jude_kernel.k02_validate import edge_topology, self_intersections  # noqa: E402
from jude_kernel.k05_measure import plane_section  # noqa: E402
from jude_kernel.shared.bvh import build_bvh  # noqa: E402

pytestmark = pytest.mark.oracle

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
TOL_MM = 1e-6  # the completion criterion: distances on identical meshes
T3_MESHES = ["self_intersection", "ghost_layer", "ghost_layer_crossing", "duplicate_faces",
             "duplicate_vertices", "extra_component", "flipped_faces", "hole_one_ring",
             "nonmanifold_edge", "nonmanifold_vertex", "degenerate_faces"]  # fmt: skip
PHANTOMS = ["T1/icosphere_s4_r75", "T1/icosphere_s5_r75", "T1/ellipsoid_s4",
            "T1/ellipsoid_asym_s4", "T1/torus_R60_r20"]  # fmt: skip
CAPS = ["T2/cap_planar_z-20", "T2/cap_tilted_15deg", "T2/cap_wavy", "T2/cap_with_top_hole"]
CGAL_CANNOT_HOLD = {  # Polyhedron_3: manifold and consistently oriented only
    "duplicate_faces": "duplicate faces",
    "flipped_faces": "inconsistent orientation",
    "nonmanifold_edge": "a non-manifold edge",
    "nonmanifold_vertex": "a non-manifold vertex",
}


def t3(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    m = decode_mesh((FIXTURES / "T3" / name / "mesh.jarr").read_bytes())
    return np.array(m.V), np.array(m.F)


def stl(rel: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = (FIXTURES / rel / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return np.array(mesh.V), np.array(mesh.F)


def polyhedron(v: NDArray[np.float64], f: NDArray[np.int32]) -> Polyhedron_3:
    poly = Polyhedron_3()
    CGAL_PMP.polygon_soup_to_polygon_mesh([Point_3(*map(float, p)) for p in v],
                                          [[int(i) for i in t] for t in f], poly)  # fmt: skip
    return poly


def meshlab(v: NDArray[np.float64], f: NDArray[np.int32]) -> object:
    ms = pymeshlab.MeshSet()
    ms.add_mesh(pymeshlab.Mesh(vertex_matrix=v, face_matrix=f.astype(np.int32)))
    return ms


# --- FN-KVL-05 vs CGAL ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", T3_MESHES)
def test_self_intersection_pairs_equal_cgal(name: str) -> None:
    v, f = t3(name)
    proper = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    poly = polyhedron(v, proper)
    if name in CGAL_CANNOT_HOLD:
        assert poly.size_of_facets() < proper.shape[0]  # the reason for excluding it holds
        return
    assert poly.size_of_facets() == proper.shape[0]
    pairs: list[object] = []
    CGAL_PMP.self_intersections(poly, pairs)
    mine = self_intersections(v, f, max_pairs=10**7).count
    assert mine == len(pairs)
    assert bool(mine) == CGAL_PMP.does_self_intersect(poly)


@pytest.mark.parametrize("rel", PHANTOMS)
def test_clean_phantoms_have_no_self_intersection_in_cgal_either(rel: str) -> None:
    v, f = stl(rel)
    assert not CGAL_PMP.does_self_intersect(polyhedron(v, f))
    assert self_intersections(v, f, max_pairs=10**7).count == 0


# --- FN-KVL-01 vs PyMeshLab and trimesh ----------------------------------------------------------


@pytest.mark.parametrize("src", [*(f"T3/{n}" for n in T3_MESHES), *PHANTOMS, *CAPS])
def test_topology_counts_equal_pymeshlab(src: str) -> None:
    v, f = t3(src[3:]) if src.startswith("T3/") else stl(src)
    proper = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    ms = meshlab(v, proper)
    measures = ms.get_topological_measures()  # type: ignore[attr-defined]
    mine = edge_topology(v, f)
    assert mine.boundary_edges == measures["boundary_edges"]
    assert mine.non_manifold_vertices == measures["non_two_manifold_vertices"]
    assert bool(mine.non_manifold_edges) == bool(measures["non_two_manifold_edges"])
    if measures["number_holes"] >= 0:  # -1: undefined on non-manifold meshes
        assert len(mine.loops) == measures["number_holes"]
    tm = trimesh.Trimesh(vertices=v, faces=proper, process=False)
    groups = trimesh.grouping.group_rows(tm.edges_sorted, require_count=None)
    assert mine.non_manifold_edges == sum(len(g) > 2 for g in groups)


@pytest.mark.parametrize("rel", CAPS)
def test_boundary_loop_lengths_equal_trimesh(rel: str) -> None:
    v, f = stl(rel)
    mesh = trimesh.Trimesh(vertices=v, faces=f, process=False)
    outline = mesh.outline()
    theirs = sorted(float(e.length(outline.vertices)) for e in outline.entities)
    mine = sorted(loop.perimeter_mm for loop in edge_topology(v, f).loops)
    assert len(mine) == len(theirs)
    assert all(abs(a - b) <= TOL_MM for a, b in zip(mine, theirs, strict=True))


# --- FN-KMS-01 vs trimesh ------------------------------------------------------------------------


@pytest.mark.parametrize("rel", PHANTOMS)
@pytest.mark.parametrize("h", [-33.3, 0.5, 21.7])
def test_section_perimeter_equals_trimesh(rel: str, h: float) -> None:
    v, f = stl(rel)
    mesh = trimesh.Trimesh(vertices=v, faces=f, process=False)
    segments = trimesh.intersections.mesh_plane(mesh, plane_normal=[0, 0, 1],
                                                plane_origin=[0, 0, h])  # fmt: skip
    theirs = math.fsum(float(np.linalg.norm(s[1] - s[0])) for s in segments)
    mine = math.fsum(c.length_mm for c in plane_section(v, f, point=[0, 0, h],
                                                         normal=[0, 0, 1]).contours)  # fmt: skip
    assert abs(mine - theirs) <= TOL_MM


# --- closest point and Hausdorff -----------------------------------------------------------------


@pytest.mark.parametrize("rel", PHANTOMS)
def test_closest_point_distances_equal_trimesh(rel: str) -> None:
    v, f = stl(rel)
    rng = np.random.Generator(np.random.PCG64(20261201))
    q = rng.normal(size=(2000, 3)) * 80.0
    mesh = trimesh.Trimesh(vertices=v, faces=f, process=False)
    _, theirs, _ = trimesh.proximity.closest_point(mesh, q)
    mine = np.sqrt(build_bvh(v, f).closest_points(q).sqdist)
    assert float(np.max(np.abs(mine - theirs))) <= TOL_MM


@pytest.mark.parametrize(("a", "b"), [("T1/icosphere_s4_r75", "T1/icosphere_s5_r75"),
                                      ("T1/ellipsoid_s4", "T1/ellipsoid_asym_s4")])  # fmt: skip
def test_vertex_hausdorff_equals_pymeshlab(a: str, b: str) -> None:
    va, fa = stl(a)
    vb, fb = stl(b)
    ms = pymeshlab.MeshSet()
    ms.add_mesh(pymeshlab.Mesh(vertex_matrix=va, face_matrix=fa.astype(np.int32)))
    ms.add_mesh(pymeshlab.Mesh(vertex_matrix=vb, face_matrix=fb.astype(np.int32)))
    res = ms.get_hausdorff_distance(
        sampledmesh=0,
        targetmesh=1,
        samplevert=True,
        sampleedge=False,
        sampleface=False,
        samplenum=va.shape[0],
    )
    mine = float(np.sqrt(build_bvh(vb, fb).closest_points(va).sqdist).max())
    assert abs(mine - float(res["max"])) <= TOL_MM
