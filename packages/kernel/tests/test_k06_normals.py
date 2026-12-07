"""UT-FN-KOP-05 / PT-FN-KOP-05: vertex normals, angle-weighted (ALG-14; TSK-KOP-05-K; IDR-20).

Completion criteria, as revised with the engineering lead on 2026-12-08 (the WBS text "within
1e-6 rad of radial" cannot hold for any discrete normal on an irregular icosphere: angle
weighting has an O(h) error at valence-6 vertices; the criterion change is drafted for
sign-off in the PR):

- **exact cases:** the cube corner normal is (±1, ±1, ±1)/√3 exactly; the 12 symmetric
  (valence-5) vertices of an icosphere are radial within 1e-6 rad (the float32 rounding of the
  STL fixture), and every vertex of a float64 icosahedron is radial to rounding;
- **convergence:** on the T1 icospheres the largest deviation from radial is below 1e-3 rad at
  level 6 and halves with every subdivision level (first-order, as expected);
- **determinism:** 100 runs give bit-identical arrays.

Invariants: flipping every face flips every normal exactly; uniform scaling by a power of two
changes nothing; a planar region is (0, 0, 1) however it is subdivided; zero-area faces add
nothing. NORMAL_UNDEFINED: a vertex whose weighted sum cancels.
"""

import itertools
import math
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k06_ops import vertex_normals
from jude_kernel.k06_ops.normals import NORMAL_UNDEFINED

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
CUBE_V = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                   [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], np.float64)  # fmt: skip
CUBE_F = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                   [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])  # fmt: skip


def normals(v: NDArray[np.float64], f: NDArray[np.int64]) -> NDArray[np.float64]:
    r = vertex_normals(v, f)
    assert r.reason_code is None and r.normals is not None, r.report
    return r.normals


def icosphere(level: int) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    data = (FIXTURES / "T1" / f"icosphere_s{level}_r75" / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F.astype(np.int64)


def radial_error(v: NDArray[np.float64], n: NDArray[np.float64]) -> NDArray[np.float64]:
    radial = v / np.linalg.norm(v, axis=1)[:, None]
    err: NDArray[np.float64] = np.arctan2(np.linalg.norm(np.cross(n, radial), axis=1),
                                          np.einsum("ij,ij->i", n, radial))  # fmt: skip
    return err


def icosahedron() -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    t = (1 + math.sqrt(5)) / 2
    v = np.array([[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t],
                  [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]],
                 np.float64)  # fmt: skip
    f = np.array([[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9],
                  [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2],
                  [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10],
                  [8, 6, 7], [9, 8, 1]])  # fmt: skip
    return v, f


# --- completion criteria (revised) ---------------------------------------------------------------


def test_completion_criterion_cube_corners_are_exact() -> None:
    n = normals(CUBE_V, CUBE_F)
    s = 1 / math.sqrt(3)
    expected = np.where(CUBE_V > 0.5, s, -s)  # each corner points away from the cube's centre
    assert np.array_equal(n, expected)


def test_completion_criterion_symmetric_vertices_are_radial() -> None:
    v, f = icosahedron()  # float64, every vertex symmetric
    assert radial_error(v, normals(v, f)).max() < 1e-15
    v, f = icosphere(5)  # float32 STL: the 12 valence-5 vertices, to the file's rounding
    valence = np.bincount(f.reshape(-1), minlength=v.shape[0])
    err = radial_error(v, normals(v, f))
    assert (valence == 5).sum() == 12 and err[valence == 5].max() < 1e-6


def test_completion_criterion_icosphere_error_is_first_order() -> None:
    levels = [4, 5] + ([6] if (FIXTURES / "T1" / "icosphere_s6_r75" / "mesh.stl").exists()
                       else [])  # fmt: skip
    worst = []
    for level in levels:
        v, f = icosphere(level)
        worst.append(float(radial_error(v, normals(v, f)).max()))
    for coarse, fine in itertools.pairwise(worst):
        assert 1.8 < coarse / fine < 2.2  # halves with every level: O(h)
    assert worst[-1] < (1e-3 if levels[-1] == 6 else 2e-3 * 2 ** (5 - levels[-1]))


def test_completion_criterion_bit_identical_across_100_runs() -> None:
    v, f = icosphere(4)
    first = normals(v, f).tobytes()
    assert all(normals(v, f).tobytes() == first for _ in range(99))


# --- invariants ----------------------------------------------------------------------------------


def test_flipping_every_face_flips_every_normal_exactly() -> None:
    v, f = icosphere(4)
    assert np.array_equal(normals(v, f[:, ::-1]), -normals(v, f))


@given(st.integers(-20, 20))
@settings(max_examples=20, deadline=None)
def test_scaling_by_a_power_of_two_changes_nothing(e: int) -> None:
    v, f = icosahedron()
    assert np.array_equal(normals(v * 2.0**e, f), normals(v, f))


def test_planar_regions_point_straight_up_however_subdivided() -> None:
    v = np.array([[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0], [1, 1, 0], [1, 0, 0]], np.float64)
    coarse = np.array([[0, 1, 2], [0, 2, 3]])
    fine = np.array([[0, 5, 4], [5, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    for f in (coarse, fine):
        n = normals(v, f)
        used = np.unique(f)
        assert np.array_equal(n[used], np.tile([0.0, 0.0, 1.0], (used.size, 1)))


def test_zero_area_faces_add_nothing() -> None:
    f = np.vstack([CUBE_F, [[0, 1, 1]]])  # a face of zero area on existing vertices
    r = vertex_normals(CUBE_V, f)
    assert r.normals is not None and r.report["degenerate_faces"] == 1
    assert np.array_equal(r.normals, normals(CUBE_V, CUBE_F))


def test_isolated_vertices_get_zero_and_are_counted() -> None:
    v = np.vstack([CUBE_V, [[9.0, 9.0, 9.0]]])
    r = vertex_normals(v, CUBE_F)
    assert r.normals is not None and r.report == {"isolated": 1, "degenerate_faces": 0}
    assert np.array_equal(r.normals[8], [0.0, 0.0, 0.0]) and not r.normals.flags.writeable


# --- NORMAL_UNDEFINED and contract ---------------------------------------------------------------


def test_cancelling_sums_are_normal_undefined() -> None:
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [5, 5, 5]], np.float64)
    r = vertex_normals(v, np.array([[0, 1, 2], [0, 2, 1]]))  # a face and its mirror
    assert (r.normals, r.reason_code) == (None, NORMAL_UNDEFINED)
    assert r.report == {"isolated": 1, "degenerate_faces": 0, "n_undefined": 3,
                        "undefined": [0, 1, 2]}  # fmt: skip


@pytest.mark.parametrize(
    ("v", "f", "match"),
    [
        (CUBE_V.astype(np.float32), CUBE_F, "V: float64"),
        (CUBE_V[:, :2].copy(), CUBE_F, "V: float64"),
        (CUBE_V, CUBE_F.astype(np.float64), "F: integer"),
        (CUBE_V, CUBE_F[:, :2], "F: integer"),
        (np.where(CUBE_V == 1, np.nan, CUBE_V), CUBE_F, "finite"),
        (CUBE_V, CUBE_F + 1, "out of range"),
        (CUBE_V, CUBE_F - 1, "out of range"),
    ],
)
def test_bad_arrays_are_contract_errors(v: object, f: object, match: str) -> None:
    with pytest.raises(KernelContractError, match=match):
        vertex_normals(v, f)
