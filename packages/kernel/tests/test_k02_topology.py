"""UT-FN-KVL-01 / PT-FN-KVL-01: edge topology, boundary loops, non-manifold elements (ALG-07).

Completion criterion (TSK-KVL-01-K):
- the VER-08 holes of known perimeter give the right loop count and perimeter, within the
  DEC-025 perimeter tolerance (0.032 mm) on the R = 75 phantoms;
- the non-manifold edge fixture is counted exactly.

The fixtures state loop counts but no perimeters. The known perimeters are therefore:
- **the T3 / T2 holes:** an independent pure-Python oracle (edge-count dictionary, fsum of
  the boundary edge lengths);
- **the analytic case of ALG-07:** a circular hole of radius r with N vertices, whose exact
  polygon perimeter is 2 N r sin(π/N).
"""

from collections import defaultdict
import json
import math
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.core.tolerances import PERIMETER_MM
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate import edge_topology

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"


def t3(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    m = decode_mesh((FIXTURES / "T3" / name / "mesh.jarr").read_bytes())
    return m.V, m.F


def stl(path: Path) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = path.read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F


def meta(name: str) -> dict[str, int]:
    out: dict[str, int] = json.loads((FIXTURES / "T3" / f"{name}.json").read_text())["defects"]
    return out


# --- an independent oracle (pure Python) ---------------------------------------------------------


def oracle(v: NDArray[np.float64], f: NDArray[np.int32]) -> dict[str, float]:
    faces = [tuple(int(x) for x in row) for row in f if len(set(row.tolist())) == 3]
    count: dict[tuple[int, int], int] = defaultdict(int)
    for a, b, c in faces:
        for p, q in ((a, b), (b, c), (c, a)):
            count[(min(p, q), max(p, q))] += 1
    boundary = [e for e, c in count.items() if c == 1]
    around: dict[int, list[int]] = defaultdict(list)
    for i, face in enumerate(faces):
        for x in face:
            around[x].append(i)
    nm_vertices = 0
    for fs in around.values():  # fans: BFS over the faces around one vertex
        seen, todo, fans = set(), list(fs), 0
        while todo:
            start = todo.pop()
            if start in seen:
                continue
            fans += 1
            stack = [start]
            while stack:
                g = stack.pop()
                if g in seen:
                    continue
                seen.add(g)
                for h in fs:
                    if h not in seen and len(set(faces[g]) & set(faces[h])) >= 2:
                        stack.append(h)
        nm_vertices += fans > 1
    used = {x for face in faces for x in face}
    return {
        "boundary_edges": len(boundary),
        "non_manifold_edges": sum(c > 2 for c in count.values()),
        "non_manifold_vertices": nm_vertices,
        "euler": len(used) - len(count) + len(faces),
        "boundary_length": math.fsum(float(np.linalg.norm(v[p] - v[q])) for p, q in boundary),
    }


def check_against_oracle(v: NDArray[np.float64], f: NDArray[np.int32]) -> None:
    r = edge_topology(v, f)
    o = oracle(v, f)
    assert r.boundary_edges == o["boundary_edges"]
    assert r.non_manifold_edges == o["non_manifold_edges"]
    assert r.non_manifold_vertices == o["non_manifold_vertices"]
    assert r.euler_characteristic == o["euler"]
    # loops partition the boundary edges; closed loops include their closing edge
    assert sum(len(lp.vertices) - (not lp.closed) for lp in r.loops) == r.boundary_edges
    total = math.fsum(lp.perimeter_mm for lp in r.loops)
    assert abs(total - o["boundary_length"]) <= 1e-9 * max(1.0, o["boundary_length"])


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_t3_hole_loop_count_and_perimeter() -> None:
    v, f = t3("hole_one_ring")
    r = edge_topology(v, f)
    assert len(r.loops) == meta("hole_one_ring")["boundary_loops"] == 1
    (loop,) = r.loops
    assert len(loop.vertices) == meta("hole_one_ring")["hole_vertices"] and loop.closed
    assert abs(loop.perimeter_mm - oracle(v, f)["boundary_length"]) <= PERIMETER_MM
    assert r.longest_loop_mm == loop.perimeter_mm and r.euler_characteristic == 1


def test_completion_criterion_coincident_vertices_open_five_holes() -> None:
    v, f = t3("duplicate_vertices")
    r = edge_topology(v, f)
    assert len(r.loops) == meta("duplicate_vertices")["boundary_loops"] == 5
    assert all(lp.closed for lp in r.loops)
    check_against_oracle(v, f)


CAPS = [("cap_planar_z-20", 1), ("cap_tilted_15deg", 1), ("cap_wavy", 1), ("cap_with_top_hole", 2)]


@pytest.mark.parametrize(("name", "loops"), CAPS)
def test_completion_criterion_t2_caps(name: str, loops: int) -> None:
    v, f = stl(FIXTURES / "T2" / name / "mesh.stl")
    r = edge_topology(v, f)
    expected = json.loads((FIXTURES / "T2" / f"{name}.json").read_text()).get("boundary_loops", 1)
    assert len(r.loops) == expected == loops
    assert [lp.perimeter_mm for lp in r.loops] == sorted((lp.perimeter_mm for lp in r.loops),
                                                         reverse=True)  # fmt: skip
    check_against_oracle(v, f)


@pytest.mark.parametrize("n", [8, 64, 360])
def test_completion_criterion_circular_hole_perimeter(n: int) -> None:  # ALG-07 numerical
    r_in, r_out = 37.5, 75.0  # R = 75 phantom scale
    t = 2 * np.pi * np.arange(n) / n
    ring = np.stack([np.cos(t), np.sin(t), np.zeros(n)], axis=1)
    v = np.vstack([ring * r_in, ring * r_out])
    i = np.arange(n)
    j = (i + 1) % n
    f = np.vstack([np.stack([i, j, j + n], axis=1), np.stack([i, j + n, i + n], axis=1)])
    rep = edge_topology(v, f.astype(np.int32))
    assert len(rep.loops) == 2 and rep.euler_characteristic == 0  # an annulus
    outer, inner = rep.loops  # sorted by perimeter, descending
    assert abs(inner.perimeter_mm - 2 * n * r_in * math.sin(math.pi / n)) <= PERIMETER_MM
    assert abs(outer.perimeter_mm - 2 * n * r_out * math.sin(math.pi / n)) <= PERIMETER_MM
    assert len(inner.vertices) == len(outer.vertices) == n


def test_completion_criterion_nonmanifold_edge_counted_exactly() -> None:
    v, f = t3("nonmanifold_edge")
    r = edge_topology(v, f)
    assert r.non_manifold_edges == meta("nonmanifold_edge")["nonmanifold_edges"] == 1
    assert len(r.non_manifold_edge_samples) == 1
    check_against_oracle(v, f)


# --- other T3 fixtures ---------------------------------------------------------------------------


def test_nonmanifold_vertex_and_isolated_vertex() -> None:
    v, f = t3("nonmanifold_vertex")
    r = edge_topology(v, f)
    d = meta("nonmanifold_vertex")
    assert (r.non_manifold_vertices, r.isolated_vertices) == (d["nonmanifold_vertices"],
                                                              d["unused_vertices"])  # fmt: skip
    check_against_oracle(v, f)


def test_index_degenerate_faces_are_left_out() -> None:
    v, f = t3("degenerate_faces")
    r = edge_topology(v, f)
    assert r.index_degenerate_faces == meta("degenerate_faces")["degenerate_faces"] == 3
    assert (r.boundary_edges, r.non_manifold_edges, r.euler_characteristic) == (0, 0, 2)


@pytest.mark.parametrize("name", ["extra_component", "flipped_faces", "duplicate_faces",
                                  "self_intersection", "ghost_layer"])  # fmt: skip
def test_t3_fixtures_match_the_oracle(name: str) -> None:
    check_against_oracle(*t3(name))


@pytest.mark.parametrize(("name", "chi"), [("icosphere_s4_r75", 2), ("ellipsoid_s4", 2),
                                           ("torus_R60_r20", 0)])  # fmt: skip
def test_closed_phantoms(name: str, chi: int) -> None:
    v, f = stl(FIXTURES / "T1" / name / "mesh.stl")
    r = edge_topology(v, f)
    assert (r.boundary_edges, r.loops, r.non_manifold_edges, r.non_manifold_vertices) == (
        0,
        (),
        0,
        0,
    )
    assert r.euler_characteristic == chi and 2 * r.n_edges == 3 * f.shape[0]  # Σ c(k) = 3m


# --- ALG-07 unit cases ---------------------------------------------------------------------------


def test_single_triangle() -> None:
    v = np.array([[0.0, 0, 0], [3, 0, 0], [0, 4, 0]])
    r = edge_topology(v, np.array([[0, 1, 2]], np.int32))
    assert (r.boundary_edges, len(r.loops), r.euler_characteristic) == (3, 1, 1)
    assert r.loops[0].vertices == (0, 1, 2) and r.loops[0].perimeter_mm == 12.0
    assert r.loops[0].centroid == (1.0, 4 / 3, 0.0)


def test_two_triangles_sharing_an_edge() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])
    r = edge_topology(v, np.array([[0, 1, 2], [0, 2, 3]], np.int32))
    assert (r.boundary_edges, len(r.loops), r.n_edges) == (4, 1, 5)
    assert r.loops[0].vertices == (0, 1, 2, 3) and r.loops[0].perimeter_mm == 4.0


def test_three_faces_on_one_edge() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1]])
    r = edge_topology(v, np.array([[0, 1, 2], [1, 0, 3], [0, 1, 4]], np.int32))
    assert r.non_manifold_edges == 1 and r.non_manifold_edge_samples == ((0, 1),)


def test_bow_tie_is_one_nonmanifold_vertex_and_splits_its_loops() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [-1, 0, 0], [-1, -1, 0]])
    r = edge_topology(v, np.array([[0, 1, 2], [0, 3, 4]], np.int32))
    assert r.non_manifold_vertices == 1 and r.non_manifold_vertex_samples == (0,)
    assert len(r.loops) == 2 and all(lp.closed and len(lp.vertices) == 3 for lp in r.loops)
    # the split is deterministic: at vertex 0 the smallest next id (1) is taken first
    assert [lp.vertices for lp in r.loops] == [(0, 1, 2), (0, 3, 4)]
    check_against_oracle(v, np.array([[0, 1, 2], [0, 3, 4]], np.int32))


def test_inconsistent_orientation_gives_open_chains() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])
    f = np.array([[0, 1, 2], [0, 3, 2]], np.int32)  # the second face is flipped
    r = edge_topology(v, f)
    assert len(r.loops) == 2 and not any(lp.closed for lp in r.loops)
    check_against_oracle(v, f)


def test_report_json_and_empty_mesh() -> None:
    doc = edge_topology(np.zeros((2, 3)), np.zeros((0, 3), np.int32)).as_json()
    assert doc["boundary_loops"] == [] and doc["longest_loop_mm"] is None
    assert doc["isolated_vertices"] == 2 and doc["euler_characteristic"] == 0
    v, f = t3("hole_one_ring")
    loop = edge_topology(v, f).as_json()["boundary_loops"][0]
    assert set(loop) == {"id", "n_vertices", "perimeter_mm", "centroid", "closed"}


@pytest.mark.parametrize(
    ("v", "f"),
    [
        (np.zeros((3, 2)), np.zeros((1, 3), np.int32)),
        (np.zeros((3, 3)), np.array([[0, 1, 3]])),
        (np.zeros((3, 3)), np.array([[0.0, 1, 2]])),
    ],
)
def test_contract(v: NDArray[np.float64], f: NDArray[np.int64]) -> None:
    with pytest.raises(KernelContractError):
        edge_topology(v, f)


# --- properties ----------------------------------------------------------------------------------


@settings(max_examples=300, deadline=None)
@given(st.data())
def test_property_matches_the_oracle_and_face_order_does_not_change_counts(
    data: st.DataObject,
) -> None:
    n = data.draw(st.integers(3, 8))
    tri = st.lists(st.integers(0, n - 1), min_size=3, max_size=3)
    f = np.array(data.draw(st.lists(tri, min_size=1, max_size=10)), np.int32)
    v = np.array(data.draw(st.lists(st.tuples(*[st.floats(-5, 5)] * 3), min_size=n,
                                    max_size=n)), float)  # fmt: skip
    check_against_oracle(v, f)
    r, rr = edge_topology(v, f), edge_topology(v, f[::-1])

    def counts(x: object) -> tuple[int, ...]:
        return tuple(
            getattr(x, k)
            for k in (
                "boundary_edges",
                "non_manifold_edges",
                "non_manifold_vertices",
                "euler_characteristic",
            )
        )

    assert counts(r) == counts(rr)
