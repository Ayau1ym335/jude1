"""UT-FN-KVL-04 / PT-FN-KVL-04: orientation consistency and outward test (ALG-10; IDR-30).

Completion criteria:
- the flipped-face fixture reports the exact inconsistent-edge count;
- a closed phantom has V > 0;
- the flipped closed phantom has V < 0.

The counts are checked against an independent pure-Python oracle (a directed half-edge
dictionary), and the volumes against exact rational arithmetic.
"""

from collections import Counter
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
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate import orientation

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"


def stl(rel: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = (FIXTURES / rel / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F


def t3(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    m = decode_mesh((FIXTURES / "T3" / name / "mesh.jarr").read_bytes())
    return m.V, m.F


def inconsistent_oracle(f: NDArray[np.int32]) -> int:
    faces = [tuple(int(x) for x in t) for t in f if len(set(t.tolist())) == 3]
    directed = Counter((a, b) for p, q, r in faces for a, b in ((p, q), (q, r), (r, p)))
    undirected = Counter((min(a, b), max(a, b)) for a, b in directed.elements())
    return sum(1 for (a, b), n in undirected.items()
               if n == 2 and (directed[(a, b)] == 2 or directed[(b, a)] == 2))  # fmt: skip


def exact_volume(v: NDArray[np.float64], f: NDArray[np.int32]) -> Fraction:
    total = Fraction(0)
    for a, b, c in f.tolist():
        p, q, r = ([Fraction(float(x)) for x in v[i]] for i in (a, b, c))
        cross = (q[1] * r[2] - q[2] * r[1], q[2] * r[0] - q[0] * r[2], q[0] * r[1] - q[1] * r[0])
        total += p[0] * cross[0] + p[1] * cross[1] + p[2] * cross[2]
    return total / 6


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_flipped_fixture_exact_inconsistent_edges() -> None:
    v, f = t3("flipped_faces")
    flipped = json.loads((FIXTURES / "T3" / "flipped_faces.json").read_text())["defects"]
    r = orientation(v, f)
    assert r.inconsistent_edges == inconsistent_oracle(f) == 3 * flipped["flipped_faces"]
    assert r.reorientation_suggested


@pytest.mark.parametrize("rel", ["T1/icosphere_s4_r75", "T1/icosphere_s5_r75", "T1/ellipsoid_s4",
                                 "T1/ellipsoid_asym_s4", "T1/torus_R60_r20"])  # fmt: skip
def test_completion_criterion_closed_phantom_positive_and_flipped_negative(rel: str) -> None:
    v, f = stl(rel)
    out = orientation(v, f)
    (c,) = out.components
    assert c.closed and c.signed_volume_mm3 is not None and c.signed_volume_mm3 > 0
    assert out.inconsistent_edges == 0 and not out.reorientation_suggested
    inv = orientation(v, f[:, ::-1])
    (ci,) = inv.components
    assert ci.signed_volume_mm3 == -c.signed_volume_mm3  # flipping all faces negates V exactly
    assert inv.inconsistent_edges == 0 and inv.reorientation_suggested  # consistent but inward
    exact = exact_volume(v, f)
    assert abs(c.signed_volume_mm3 - float(exact)) <= 1e-9 * float(exact)


def test_icosphere_volume_below_the_ball() -> None:  # ALG-10 numerical
    v, f = stl("T1/icosphere_s4_r75")
    (c,) = orientation(v, f).components
    ball = 4 / 3 * math.pi * 75.0**3
    assert c.signed_volume_mm3 is not None and 0.99 * ball < c.signed_volume_mm3 < ball


# --- ALG-10 unit cases ---------------------------------------------------------------------------


def test_one_flipped_face_gives_three_inconsistent_edges() -> None:
    v, f = stl("T1/icosphere_s4_r75")
    g = f.copy()
    g[7] = g[7, ::-1]
    assert orientation(v, g).inconsistent_edges == 3


def test_translation_leaves_the_volume_unchanged() -> None:
    v, f = stl("T1/ellipsoid_asym_s4")
    base = orientation(v, f).components[0].signed_volume_mm3
    moved = orientation(v + np.array([1000.0, -512.0, 77.0]), f).components[0].signed_volume_mm3
    assert base is not None and moved is not None and abs(moved - base) <= 1e-9 * base


def test_open_scan_gets_a_hint_only() -> None:
    v, f = stl("T2/cap_planar_z-20")
    (c,) = orientation(v, f).components
    assert (c.closed, c.signed_volume_mm3, c.outward_hint) == (False, None, True)
    (ci,) = orientation(v, f[:, ::-1]).components
    assert ci.outward_hint is False and orientation(v, f[:, ::-1]).reorientation_suggested


def test_components_are_reported_separately_and_ordered() -> None:
    v, f = t3("extra_component")
    r = orientation(v, f)
    assert [c.faces for c in r.components] == [320, 80] and all(c.closed for c in r.components)
    g = f.copy()
    g[320:] = g[320:, ::-1]  # only the small component inward
    r2 = orientation(v, g)
    assert r2.components[0].outward is True and r2.components[1].outward is False
    assert r2.reorientation_suggested and r2.inconsistent_edges == 0


def test_non_manifold_edges_are_not_counted_as_inconsistent() -> None:
    v, f = t3("nonmanifold_edge")
    r = orientation(v, f)
    assert r.inconsistent_edges == inconsistent_oracle(f) == 0
    assert all(not c.closed for c in r.components)  # the fin edge opens both


def test_report_json_and_empty() -> None:
    doc = orientation(*stl("T1/icosphere_s4_r75")).as_json()
    assert set(doc) == {"inconsistent_edges", "components", "reorientation_suggested"}
    assert set(doc["components"][0]) == {"faces", "closed", "signed_volume_mm3", "outward_hint"}
    empty = orientation(np.zeros((3, 3)), np.array([[0, 0, 1]], np.int32))
    assert (empty.inconsistent_edges, empty.components) == (0, ())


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
        orientation(v, f)


# --- properties ----------------------------------------------------------------------------------

V4, F4 = stl("T1/icosphere_s4_r75")


@settings(max_examples=100, deadline=None)
@given(st.sets(st.integers(0, F4.shape[0] - 1), max_size=40))
def test_property_flipping_any_set_of_faces_matches_the_oracle(flips: set[int]) -> None:
    g = F4.copy()
    idx = sorted(flips)
    g[idx] = g[idx, ::-1]
    r = orientation(V4, g)
    assert r.inconsistent_edges == inconsistent_oracle(g)
    assert r.reorientation_suggested == (r.inconsistent_edges > 0 or len(idx) == F4.shape[0])


def test_non_manifold_edge_with_same_direction_faces_is_not_inconsistent() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1]])
    f = np.array([[0, 1, 2], [0, 1, 3], [1, 0, 4]], np.int32)  # three faces on edge 0-1
    assert orientation(v, f).inconsistent_edges == inconsistent_oracle(f) == 0


def test_components_largest_first_even_when_listed_last() -> None:
    v, f = t3("extra_component")
    reordered = np.concatenate([f[320:], f[:320]])  # the small component first
    assert [c.faces for c in orientation(v, reordered).components] == [320, 80]


def test_far_translation_keeps_the_volume() -> None:  # the centroid shift prevents cancellation
    v, f = stl("T1/ellipsoid_asym_s4")
    base = orientation(v, f).components[0].signed_volume_mm3
    far = orientation(v + 1.0e6, f).components[0].signed_volume_mm3
    assert base is not None and far is not None and abs(far - base) <= 1e-6 * base
