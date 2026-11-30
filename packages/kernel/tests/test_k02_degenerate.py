"""UT-FN-KVL-02 / PT-FN-KVL-02: degenerate face detection (ALG-08; IDR-22; TSK-KVL-02-K).

Completion criterion: seeded zero-area and repeated-index faces are counted exactly; clean
phantoms report 0.

- **Repeated index:** the T3 fixture ``degenerate_faces`` seeds 3 such faces.
- **Zero area with distinct indices:** seeded here into a phantom, with integer coordinates so
  that the three points are collinear exactly in float64.

IDR-22: exact collinearity, ε_area = 0. A face one ulp off the line is not degenerate.
"""

import json
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate import EPSILON_AREA_MM2, degenerate_faces

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"


def phantom(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = (FIXTURES / "T1" / name / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F


def seed(
    v: NDArray[np.float64], f: NDArray[np.int32]
) -> tuple[NDArray[np.float64], NDArray[np.int32], list[int], list[int]]:
    """Append 4 exactly collinear faces and 2 repeated-index faces; return their face ids."""
    n, m = v.shape[0], f.shape[0]
    line = np.array([[0.0, 0, 0], [1, 2, 3], [2, 4, 6], [-3, -6, -9], [10, 0, 0], [20, 0, 0],
                     [30, 0, 0]])  # fmt: skip
    collinear = np.array([[0, 1, 2], [1, 3, 2], [4, 5, 6], [6, 4, 5]]) + n
    repeated = np.array([[0, 0, 1], [2, 3, 3]])
    faces = np.concatenate([f, collinear, repeated]).astype(np.int32)
    return (np.concatenate([v, line]), faces, list(range(m, m + 4)), [m + 4, m + 5])


# --- completion criterion ------------------------------------------------------------------------


def test_completion_criterion_t3_repeated_index_faces_counted_exactly() -> None:
    m = decode_mesh((FIXTURES / "T3" / "degenerate_faces" / "mesh.jarr").read_bytes())
    expected = json.loads((FIXTURES / "T3" / "degenerate_faces.json").read_text())["defects"]
    r = degenerate_faces(m.V, m.F)
    assert r.degenerate_faces == expected["degenerate_faces"] == 3
    assert r.repeated_index.tolist() == [m.n_faces - 3, m.n_faces - 2, m.n_faces - 1]


def test_completion_criterion_seeded_zero_area_and_repeated_index_counted_exactly() -> None:
    v, f, collinear, repeated = seed(*phantom("icosphere_s4_r75"))
    r = degenerate_faces(v, f)
    assert r.collinear.tolist() == collinear and r.repeated_index.tolist() == repeated
    assert r.degenerate_faces == 6 and list(r.samples) == sorted(collinear + repeated)
    # the min-angle diagnostic covers only non-degenerate faces (a collinear face has 0°)
    assert r.min_angle_face not in collinear + repeated and r.min_angle_deg is not None
    assert r.min_angle_deg > 0
    doc = r.as_json()
    assert (doc["degenerate_faces"], doc["collinear_faces"], doc["repeated_index_faces"]) == (
        6,
        4,
        2,
    )
    assert doc["epsilon_area_mm2"] == EPSILON_AREA_MM2 == 0.0


@pytest.mark.parametrize("name", ["icosphere_s4_r75", "icosphere_s5_r75", "ellipsoid_s4",
                                  "ellipsoid_asym_s4", "torus_R60_r20"])  # fmt: skip
def test_completion_criterion_clean_phantoms_report_zero(name: str) -> None:
    r = degenerate_faces(*phantom(name))
    assert (r.degenerate_faces, r.samples) == (0, ())
    assert r.min_angle_deg is not None and 0 < r.min_angle_deg <= 60


# --- ALG-08 unit cases ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pts", "expected"),
    [
        ([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]], (0, 0)),  # valid
        ([[0.0, 0, 0], [1, 1, 1], [2, 2, 2]], (0, 1)),  # collinear
        ([[0.0, 0, 0], [0, 0, 0], [1, 0, 0]], (0, 1)),  # two equal points: zero area
        ([[5.0, 5, 5], [5, 5, 5], [5, 5, 5]], (0, 1)),  # a point
        ([[0.0, 0, 0], [0, 0, 7], [0, 0, -3]], (0, 1)),  # collinear along z (xy projection 0)
    ],
)
def test_alg08_faces(pts: list[list[float]], expected: tuple[int, int]) -> None:
    r = degenerate_faces(np.array(pts), np.array([[0, 1, 2]], np.int32))
    assert (r.repeated_index.size, r.collinear.size) == expected


def test_repeated_index_wins_over_geometry() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])
    r = degenerate_faces(v, np.array([[0, 1, 1], [1, 1, 1]], np.int32))
    assert r.repeated_index.tolist() == [0, 1] and r.collinear.size == 0


def test_no_epsilon_one_ulp_off_the_line_is_not_degenerate() -> None:
    a, b = np.array([0.0, 0, 0]), np.array([1.0, 1, 1])
    c = np.array([2.0, 2, np.nextafter(2.0, 3.0)])
    r = degenerate_faces(np.stack([a, b, c]), np.array([[0, 1, 2]], np.int32))
    assert r.degenerate_faces == 0
    assert r.min_angle_deg is not None and r.min_angle_deg < 1e-6  # a sliver: diagnostic only


def test_tiny_and_huge_coordinates_stay_exact() -> None:  # outside the float filter's domain
    pts = np.array([[0.0, 0, 0], [1, 2, 3], [2, 4, 6], [1, 0, 0]])
    f = np.array([[0, 1, 2], [0, 1, 3]], np.int32)
    for s in (2.0**-300, 2.0**300):
        r = degenerate_faces(pts * s, f)
        assert r.collinear.tolist() == [0]
        assert r.min_angle_deg == pytest.approx(degenerate_faces(pts, f).min_angle_deg)


def test_min_angle_diagnostic() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [10, 0, 0], [11, 0, 0], [10, 0.01, 0]])
    r = degenerate_faces(v, np.array([[0, 1, 2], [3, 4, 5]], np.int32))
    assert r.min_angle_face == 1 and r.min_angle_deg == pytest.approx(np.degrees(np.arctan(0.01)))
    empty = degenerate_faces(np.zeros((0, 3)), np.zeros((0, 3), np.int32))
    assert (empty.degenerate_faces, empty.min_angle_deg, empty.min_angle_face) == (0, None, None)


@pytest.mark.parametrize(
    ("v", "f"),
    [
        (np.zeros((3, 2)), np.zeros((1, 3), np.int32)),
        (np.zeros((3, 3)), np.array([[0, 1, 3]])),
        (np.zeros((3, 3)), np.array([[0.0, 1, 2]])),
        (np.array([[0.0, 0, 0], [np.nan, 0, 0], [0, 1, 0]]), np.array([[0, 1, 2]])),
    ],
)
def test_contract(v: NDArray[np.float64], f: NDArray[np.int64]) -> None:
    with pytest.raises(KernelContractError):
        degenerate_faces(v, f)


# --- invariants ----------------------------------------------------------------------------------


def test_scale_by_powers_of_two_and_axis_permutation_keep_the_count() -> None:
    v, f, *_ = seed(*phantom("icosphere_s4_r75"))
    base = degenerate_faces(v, f)
    for k in (-40, 7, 100):
        assert degenerate_faces(v * 2.0**k, f).degenerate_faces == base.degenerate_faces
    assert degenerate_faces(v[:, [2, 0, 1]], f).degenerate_faces == base.degenerate_faces


pool = st.sampled_from([-2.0, -1.0, 0.0, 1.0, 2.0])  # few values: many exact collinear triples


@settings(max_examples=300, deadline=None)
@given(st.data())
def test_property_exact_oracle_and_face_order(data: st.DataObject) -> None:
    n = data.draw(st.integers(1, 7))
    v = np.array(data.draw(st.lists(st.tuples(pool, pool, pool), min_size=n, max_size=n)), float)
    tri = st.lists(st.integers(0, n - 1), min_size=3, max_size=3)
    f = np.array(data.draw(st.lists(tri, min_size=1, max_size=12)), np.int32)
    r = degenerate_faces(v, f)
    # oracle: integer coordinates, so the cross product is exact in Python ints
    expected = []
    for i, (a, b, c) in enumerate(f.tolist()):
        p, q, s = (np.array(v[x], dtype=object).astype(int) for x in (a, b, c))
        cross = np.cross(q - p, s - p)
        if len({a, b, c}) < 3 or not any(int(x) for x in cross):
            expected.append(i)
    assert sorted(r.repeated_index.tolist() + r.collinear.tolist()) == expected
    perm = np.argsort((np.arange(f.shape[0]) * 7) % max(f.shape[0], 1), kind="stable")
    assert degenerate_faces(v, f[perm]).degenerate_faces == r.degenerate_faces
