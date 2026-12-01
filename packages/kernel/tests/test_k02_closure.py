"""UT-FN-KVL-06 / PT-FN-KVL-06: watertightness, volume and bounding box (ALG-12; TSK-KVL-06-K).

Completion criterion: the R = 75 mm sphere phantom at subdivision 6 reproduces the DEC-025
table's relative volume error of about -1.4·10⁻⁴. The phantom is rebuilt here with the
fixture generator (``icosphere(6, 75)``), so the test runs where the large generated STL
fixtures are absent.
"""

from fractions import Fraction
import math
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k02_validate import closure_metrics, edge_topology

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
CUBE_V = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                   [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])  # fmt: skip
CUBE_F = np.array([[0, 3, 2], [0, 2, 1], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                   [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])  # fmt: skip


def exact_volume(v: NDArray[np.float64], f: NDArray[np.int64]) -> Fraction:
    total = Fraction(0)
    for a, b, c in f.tolist():
        p, q, r = ([Fraction(float(x)) for x in v[i]] for i in (a, b, c))
        total += (p[0] * (q[1] * r[2] - q[2] * r[1]) + p[1] * (q[2] * r[0] - q[0] * r[2])
                  + p[2] * (q[0] * r[1] - q[1] * r[0]))  # fmt: skip
    return total / 6


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_s6_sphere_relative_volume_error() -> None:
    v, f = icosphere(6, 75.0)
    assert f.shape[0] == 81_920
    m = closure_metrics(v, f)
    assert m.watertight and m.volume_mm3 is not None
    rel = m.volume_mm3 / (4.0 / 3.0 * math.pi * 75.0**3) - 1.0
    assert round(rel, 5) == -1.4e-4  # the DEC-025 table value, to its 2 significant digits
    assert -1.45e-4 < rel < -1.35e-4
    stl = FIXTURES / "T1" / "icosphere_s6_r75" / "mesh.stl"
    if stl.exists():  # the generated fixture, where present, gives the same within float32
        from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl

        data = stl.read_bytes()
        mesh = from_soup(parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup,  # type: ignore[arg-type]
                         max_faces=10**7).mesh  # fmt: skip
        assert mesh is not None
        vol = closure_metrics(mesh.V, mesh.F).volume_mm3
        assert vol is not None and abs(vol - m.volume_mm3) <= 1e-6 * m.volume_mm3


# --- ALG-12 cases --------------------------------------------------------------------------------


def test_unit_cube_is_one() -> None:
    m = closure_metrics(CUBE_V, CUBE_F)
    assert (m.watertight, m.volume_mm3) == (True, 1.0)
    assert (m.bbox_min, m.bbox_max, m.extents_mm) == ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0),
                                                       (1.0, 1.0, 1.0))  # fmt: skip


def test_tetrahedron_analytic() -> None:
    v = np.array([[0.0, 0, 0], [3, 0, 0], [0, 4, 0], [0, 0, 5]])
    f = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    assert closure_metrics(v, f).volume_mm3 == 10.0  # 3 * 4 * 5 / 6


def test_open_mesh_has_no_volume() -> None:
    m = closure_metrics(CUBE_V, CUBE_F[:-1])
    assert (m.watertight, m.volume_mm3) == (False, None) and m.bbox_max == (1.0, 1.0, 1.0)
    hole = decode_mesh((FIXTURES / "T3" / "hole_one_ring" / "mesh.jarr").read_bytes())
    assert closure_metrics(hole.V, hole.F).volume_mm3 is None


def test_non_manifold_mesh_is_not_watertight() -> None:
    m = decode_mesh((FIXTURES / "T3" / "nonmanifold_edge" / "mesh.jarr").read_bytes())
    assert not closure_metrics(m.V, m.F).watertight


def test_two_closed_components_add_up() -> None:
    v = np.concatenate([CUBE_V, CUBE_V + 5.0])
    f = np.concatenate([CUBE_F, CUBE_F + 8])
    m = closure_metrics(v, f)
    assert m.volume_mm3 == 2.0 and m.bbox_max == (6.0, 6.0, 6.0)


def test_far_translation_changes_the_volume_by_less_than_1e_9() -> None:  # ALG-12 numerical
    v, f = icosphere(4, 75.0)
    base = closure_metrics(v, f).volume_mm3
    far = closure_metrics(v + 1.0e4, f).volume_mm3
    assert base is not None and far is not None and abs(far - base) <= 1e-9 * base
    assert abs(base - float(exact_volume(v, f.astype(np.int64)))) <= 1e-12 * base


def test_inward_mesh_has_negative_volume() -> None:
    m = closure_metrics(CUBE_V, CUBE_F[:, ::-1])
    assert m.watertight and m.volume_mm3 == -1.0


def test_json_and_empty() -> None:
    doc = closure_metrics(CUBE_V, CUBE_F).as_json()
    assert doc == {"watertight": True, "volume_mm3": 1.0, "bbox_min": [0.0, 0.0, 0.0],
                   "bbox_max": [1.0, 1.0, 1.0], "extents_mm": [1.0, 1.0, 1.0]}  # fmt: skip
    empty = closure_metrics(np.zeros((0, 3)), np.zeros((0, 3), np.int64))
    assert empty.as_json()["bbox_min"] is None and not empty.watertight
    no_faces = closure_metrics(CUBE_V, np.zeros((0, 3), np.int64))
    assert (no_faces.watertight, no_faces.bbox_max) == (False, (1.0, 1.0, 1.0))


def test_contract() -> None:
    with pytest.raises(KernelContractError):
        closure_metrics(np.zeros((3, 2)), np.zeros((1, 3), np.int64))
    with pytest.raises(KernelContractError):
        closure_metrics(np.zeros((3, 3)), np.array([[0, 1, 9]]))


# --- invariants ----------------------------------------------------------------------------------

V4, F4 = icosphere(3, 75.0)
angle = st.floats(-math.pi, math.pi, allow_nan=False)
shift = st.floats(-500, 500, allow_nan=False)


@settings(max_examples=60, deadline=None)
@given(angle, angle, st.tuples(shift, shift, shift))
def test_property_rigid_motion_keeps_the_volume_and_bbox_of_union_contains_parts(
    a: float, b: float, t: tuple[float, float, float]
) -> None:
    ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
    rz = np.array([[ca, -sa, 0], [sa, ca, 0], [0, 0, 1.0]])
    rx = np.array([[1.0, 0, 0], [0, cb, -sb], [0, sb, cb]])
    r = rz @ rx
    moved = V4 @ r.T + np.array(t)
    base = closure_metrics(V4, F4).volume_mm3
    after = closure_metrics(moved, F4).volume_mm3
    assert base is not None and after is not None and abs(after - base) <= 1e-9 * base
    union = closure_metrics(np.concatenate([V4, moved]), np.concatenate([F4, F4 + len(V4)]))
    for part in (closure_metrics(V4, F4), closure_metrics(moved, F4)):
        assert part.bbox_min is not None and part.bbox_max is not None
        assert union.bbox_min is not None and union.bbox_max is not None
        assert all(u <= p for u, p in zip(union.bbox_min, part.bbox_min, strict=True))
        assert all(u >= p for u, p in zip(union.bbox_max, part.bbox_max, strict=True))


def test_closed_but_non_manifold_is_not_watertight() -> None:
    # a second unit cube moved by (1, -1, 0): its vertices 3 and 7 land on the first cube's
    # vertices 1 and 5, so the two closed cubes share the edge 1-5 (4 faces on it)
    v = np.concatenate([CUBE_V, CUBE_V + np.array([1.0, -1.0, 0.0])])
    second = CUBE_F + 8
    second = np.where(second == 11, 1, np.where(second == 15, 5, second))
    f = np.concatenate([CUBE_F, second])
    topo = edge_topology(v, f)
    assert (topo.boundary_edges, topo.non_manifold_edges) == (0, 1)  # the premise
    m = closure_metrics(v, f)
    assert not m.watertight and m.volume_mm3 is None


def test_extents_of_a_box_away_from_the_origin() -> None:
    m = closure_metrics(CUBE_V * [2.0, 3.0, 4.0] + 10.0, CUBE_F)
    assert m.extents_mm == (2.0, 3.0, 4.0) and m.bbox_min == (10.0, 10.0, 10.0)


def test_very_far_translation_still_exact_thanks_to_the_box_centre() -> None:
    v, f = icosphere(3, 75.0)
    base = closure_metrics(v, f).volume_mm3
    far = closure_metrics(v + 1.0e7, f).volume_mm3
    assert base is not None and far is not None and abs(far - base) <= 1e-9 * base
