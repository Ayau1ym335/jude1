"""UT-FN-KMS-01 / PT-FN-KMS-01: plane section to contours (ALG-23; TSK-KMS-01-K).

Completion criteria:
- the section of the sphere of radius R has a perimeter within 0.032 mm (DEC-025) of
  2π√(R² - h²), on the subdivision-6 phantom;
- a plane through a vertex produces no duplicate points. By the user's decision of
  2026-11-30 (T14 / ALG-23) this means each crossed edge yields exactly one point and appears
  exactly once. Points of different edges that meet at a vertex on the plane coincide; they
  are kept, as the exact T14 oracle expects.
"""

from fractions import Fraction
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
from jude_kernel.k05_measure import Section, plane_section

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
T14 = json.loads((FIXTURES / "T14" / "ties.json").read_text())["plane_sections"]["cases"]


def stl(path: Path) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = path.read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F


def t14_mesh(kind: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    name = "cube_40" if kind == "cube" else "octahedron_40"
    m = decode_mesh((FIXTURES / "T14" / "ties" / f"{name}.jarr").read_bytes())
    return m.V, m.F


def one_point_per_crossed_edge(s: Section) -> None:
    edges = [tuple(e) for c in s.contours for e in c.edges.tolist()]
    assert len(edges) == len(set(edges)) == s.crossed_edges  # each crossed edge, exactly once


def same_cycle(got: list[tuple[Fraction, ...]], want: list[tuple[Fraction, ...]]) -> bool:
    n = len(want)
    if len(got) != n:
        return False
    for seq in (got, got[::-1]):
        for k in range(n):
            if seq[k:] + seq[:k] == want:
                return True
    return n == 0


# --- completion criteria -------------------------------------------------------------------------


@pytest.mark.parametrize("h", [0.0, 20.0, -35.5, 60.0])
def test_completion_criterion_sphere_section_perimeter_on_the_s6_phantom(h: float) -> None:
    """Holds for |h| <= 60 mm (0.8 R). Nearer the pole a plane meets the surface at a grazing
    angle, which magnifies the mesh's chord error: 0.11 mm at h = 74. That error belongs to the
    phantom, not to the section (ALG-23 §5)."""
    path = FIXTURES / "T1" / "icosphere_s6_r75" / "mesh.stl"
    if not path.exists():
        pytest.skip("generated fixture (jude-fixtures build): icosphere_s6_r75")
    v, f = stl(path)
    s = plane_section(v, f, point=[0, 0, h], normal=[0, 0, 1])
    (c,) = s.contours
    assert c.closed
    assert abs(c.length_mm - 2 * math.pi * math.sqrt(75.0**2 - h**2)) <= PERIMETER_MM
    one_point_per_crossed_edge(s)


@pytest.mark.parametrize("name", sorted(T14))
def test_completion_criterion_t14_exact_sections(name: str) -> None:
    case = T14[name]
    v, f = t14_mesh(case["mesh"])
    s = plane_section(v, f, point=case["plane"]["point"], normal=case["plane"]["normal"])
    assert (len(s.contours), s.crossed_edges, s.vertices_on_plane) == (
        case["n_contours"],
        case["crossed_edges"],
        case["vertices_on_plane"],
    )
    one_point_per_crossed_edge(s)
    for got, want in zip(s.contours, case["contours"], strict=True):
        assert got.closed == want["closed"] and got.points.shape[0] == want["n_points"]
        assert round(got.length_mm, 9) == want["length"]
        exact = [tuple(Fraction(c) for c in p) for p in want["points"]]
        mine = [tuple(Fraction(float(c)) for c in p) for p in got.points]
        assert same_cycle(mine, exact)  # the same points, bit for bit, in the same cycle


def test_completion_criterion_plane_through_a_vertex_never_repeats_an_edge() -> None:
    v, f = stl(FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.stl")
    top = int(np.argmax(v[:, 2]))
    for k in (top, 0, 17):  # planes through vertices: horizontal, and through vertex k
        s = plane_section(v, f, point=v[k], normal=[0, 0, 1])
        one_point_per_crossed_edge(s)
        assert all(c.closed for c in s.contours)
        assert s.vertices_on_plane >= 1


# --- ALG-23 cases --------------------------------------------------------------------------------


def test_tetrahedron_cut_through_an_edge() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    f = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], np.int32)
    # x = 0 holds v0, v2, v3 (d = 0 counts as positive); only v1 is negative
    s = plane_section(v, f, point=[0, 0, 0], normal=[-1, 0, 0])
    assert s.vertices_on_plane == 3 and s.crossed_edges == 3
    (c,) = s.contours
    assert c.closed and {tuple(p) for p in c.points.tolist()} == {(0, 0, 0), (0, 1, 0), (0, 0, 1)}
    one_point_per_crossed_edge(s)
    # the face plane touching from one side crosses nothing (tie rule)
    assert plane_section(v, f, point=[0, 0, 0], normal=[0, 0, 1]).contours == ()


def test_cube_cut_through_vertices_is_ordered_ccw_from_the_smallest_edge() -> None:
    v, f = t14_mesh("cube")
    n = np.array([1.0, -1, 0])
    (c,) = plane_section(v, f, point=[0, 0, 0], normal=n).contours
    assert tuple(c.edges[0]) == min(tuple(e) for e in c.edges.tolist())
    area = np.cross(c.points, np.roll(c.points, -1, axis=0)).sum(axis=0) @ n
    assert area > 0


def test_open_polyline_on_an_open_cap_ends_on_boundary_edges() -> None:
    v, f = stl(FIXTURES / "T2" / "cap_planar_z-20" / "mesh.stl")
    s = plane_section(v, f, point=[0, 0, 0], normal=[1, 0, 0])
    (c,) = s.contours
    assert not c.closed and tuple(c.edges[0]) < tuple(c.edges[-1])  # starts at the smaller end
    one_point_per_crossed_edge(s)


def test_open_polyline_order_and_length_on_a_single_triangle() -> None:
    v = np.array([[0.0, 0, 0], [4, 0, 0], [0, 4, 0]])
    s = plane_section(v, np.array([[0, 1, 2]], np.int32), point=[1, 0, 0], normal=[1, 0, 0])
    (c,) = s.contours
    assert not c.closed and c.edges.tolist() == [[0, 1], [1, 2]]  # from the smaller end key
    assert c.points.tolist() == [[1.0, 0.0, 0.0], [1.0, 3.0, 0.0]]
    assert c.length_mm == 3.0  # no closing segment on an open polyline


def test_plane_coordinates_with_caller_axes() -> None:
    v, f = t14_mesh("cube")
    s = plane_section(v, f, point=[0, 0, 20], normal=[0, 0, 1], axes=([1, 0, 0], [0, 1, 0]))
    (c,) = s.contours
    assert c.plane_points is not None
    assert np.array_equal(c.plane_points, c.points[:, :2])
    doc = s.as_json()
    assert doc["closed"] == [c.plane_points.tolist()] and doc["open"] == []
    assert doc["lengths_mm"] == [160.0]


@pytest.mark.parametrize("z", [40.000000001, 100.0, -5.0])
def test_plane_missing_or_touching_gives_no_contour(z: float) -> None:
    v, f = t14_mesh("cube")
    s = plane_section(v, f, point=[0, 0, z], normal=[0, 0, 1])
    assert (s.contours, s.crossed_edges) == ((), 0)


def test_one_ulp_offsets_stay_topologically_consistent() -> None:
    v, f = stl(FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.stl")
    z = float(v[5, 2])
    for h in (np.nextafter(z, -np.inf), z, np.nextafter(z, np.inf)):
        s = plane_section(v, f, point=[0, 0, h], normal=[0, 0, 1])
        assert s.contours and all(c.closed for c in s.contours)
        one_point_per_crossed_edge(s)


@pytest.mark.parametrize(
    "kw",
    [
        {"point": [0, 0], "normal": [0, 0, 1]},
        {"point": [0, 0, 0], "normal": [0, 0, 0]},
        {"point": [0, 0, np.nan], "normal": [0, 0, 1]},
        {"point": [0, 0, 0], "normal": [0, 0, 1], "axes": ([1, 0], [0, 1, 0])},
    ],
)
def test_contract(kw: dict[str, object]) -> None:
    v, f = t14_mesh("cube")
    with pytest.raises(KernelContractError):
        plane_section(v, f, **kw)  # type: ignore[arg-type]


def test_contract_mesh_shape() -> None:
    with pytest.raises(KernelContractError):
        plane_section(np.zeros((3, 3)), np.array([[0, 1, 5]]), point=[0, 0, 0], normal=[0, 0, 1])


# --- properties ----------------------------------------------------------------------------------

V4, F4 = stl(FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.stl")
unit = st.floats(-1, 1, allow_nan=False)


@settings(max_examples=150, deadline=None)
@given(st.tuples(unit, unit, unit).filter(lambda n: any(abs(x) > 1e-3 for x in n)),
       st.floats(-70, 70, allow_nan=False))  # fmt: skip
def test_property_closed_mesh_gives_closed_contours_and_one_point_per_edge(
    n: tuple[float, float, float], offset: float
) -> None:
    normal = np.array(n)
    point = normal / np.linalg.norm(normal) * offset
    s = plane_section(V4, F4, point=point, normal=normal)
    one_point_per_crossed_edge(s)
    assert all(c.closed for c in s.contours)
    assert sum(c.points.shape[0] for c in s.contours) == s.crossed_edges
    again = plane_section(V4, F4, point=point, normal=normal)
    assert all(np.array_equal(a.points, b.points) for a, b in zip(s.contours, again.contours,
                                                                     strict=True))  # fmt: skip
