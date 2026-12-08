"""UT-FN-KCP-04 / PT-FN-KCP-04: one-sided vertex-to-surface distance statistics (ALG-41;
TSK-KCP-04-K).

Completion criterion: matches brute force on 10^3 points within 1e-9 mm (the brute force below
visits every face with the same exact primitive, so the distances agree bit for bit). ALG-41:
hand fields; the statistics of d + c are those of d shifted by c; regions.
"""

import math
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k07_compare import FieldStats, field_stats, one_sided_hausdorff, vertex_distances
from jude_kernel.shared.bvh import build_bvh, closest_point_triangle
from jude_kernel.shared.jit import kernel_jit

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"


def load(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = (FIXTURES / "T1" / name / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F.astype(np.int32)


@kernel_jit
def _brute(q: Any, v: Any, f: Any) -> Any:
    out = np.full(q.shape[0], np.inf)
    tmp = np.empty(6)
    for i in range(q.shape[0]):
        for j in range(f.shape[0]):
            d2, _ = closest_point_triangle(q[i], v[f[j, 0]], v[f[j, 1]], v[f[j, 2]], tmp)
            if d2 < out[i]:
                out[i] = d2
    return np.sqrt(out)


def halton(v: NDArray[np.float64], n: int) -> NDArray[np.float64]:
    unit = np.zeros((n, 3))
    idx = np.arange(1, n + 1)
    for d, base in enumerate((2, 3, 5)):
        f, i = 1.0, idx.copy()
        while np.any(i > 0):
            f /= base
            unit[:, d] += f * (i % base)
            i //= base
    lo, hi = v.min(axis=0), v.max(axis=0)
    out: NDArray[np.float64] = lo - 0.3 * (hi - lo) + unit * 1.6 * (hi - lo)
    return out


# --- completion criterion ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["icosphere_s4_r75", "ellipsoid_asym_s4", "torus_R60_r20"])
def test_completion_criterion_matches_brute_force_on_1000_points(name: str) -> None:
    v, f = load(name)
    q = halton(v, 1000)
    d = vertex_distances(q, build_bvh(v, f))
    brute = _brute(q, v, f)
    assert np.max(np.abs(d - brute)) <= 1e-9
    assert np.array_equal(d, brute)  # in fact bit-identical: the same primitive
    stats = one_sided_hausdorff(q, build_bvh(v, f))
    assert stats.max == float(brute.max()) and stats.argmax == int(np.argmax(brute))
    assert stats.n == 1000 and stats.min == float(brute.min())


# --- ALG-41: hand fields, shift, regions ---------------------------------------------------------


def test_hand_field() -> None:
    s = field_stats([3.0, 4.0, 0.0, 4.0])
    assert isinstance(s, FieldStats)
    assert (s.n, s.min, s.max, s.mean, s.argmax) == (4, 0.0, 4.0, 2.75, 1)  # first maximum
    assert s.rms == math.sqrt((9 + 16 + 0 + 16) / 4)
    assert s.as_json() == {"n": 4, "min_mm": 0.0, "max_mm": 4.0, "mean_mm": 2.75,
                           "rms_mm": s.rms, "argmax": 1}  # fmt: skip


def test_summation_order_does_not_matter() -> None:
    values = [1e16, 1.0, -1e16, 1.0]  # naive left-to-right sum loses the ones
    assert field_stats(values).mean == 0.5  # type: ignore[union-attr]
    assert field_stats(values[::-1]).mean == 0.5  # type: ignore[union-attr]


@settings(max_examples=80, deadline=None)
@given(
    st.lists(st.floats(-1e3, 1e3), min_size=1, max_size=50),
    st.floats(-1e3, 1e3),
)
def test_stats_of_field_plus_c_shift_by_c(values: list[float], c: float) -> None:
    a = field_stats(values)
    b = field_stats([x + c for x in values])
    assert isinstance(a, FieldStats) and isinstance(b, FieldStats)
    scale = max(1.0, *(abs(x) for x in values), abs(c))
    for name in ("min", "max", "mean"):
        assert getattr(b, name) == pytest.approx(getattr(a, name) + c, abs=4e-16 * scale * 4)
    assert (a.n, b.n) == (len(values), len(values))


def test_per_region_statistics() -> None:
    d = [1.0, 5.0, 2.0, 2.0, 7.0]
    labels = np.array([2, 0, 2, 0, 2])
    by = field_stats(d, labels)
    assert isinstance(by, dict) and list(by) == [0, 2]  # ascending labels
    assert (by[0].n, by[0].max, by[0].argmax, by[0].mean) == (2, 5.0, 1, 3.5)
    assert (by[2].n, by[2].min, by[2].max, by[2].argmax) == (3, 1.0, 7.0, 4)


# --- geometry ------------------------------------------------------------------------------------


def test_points_on_the_surface_are_at_zero() -> None:
    v, f = load("icosphere_s4_r75")
    s = one_sided_hausdorff(v, build_bvh(v, f))
    assert (s.max, s.rms) == (0.0, 0.0)


def test_heights_above_a_triangle_are_exact() -> None:
    v = np.array([[0.0, 0.0, 0.0], [8.0, 0.0, 0.0], [0.0, 8.0, 0.0]])
    f = np.array([[0, 1, 2]], np.int32)
    q = np.array([[1.0, 1.0, 0.5], [2.0, 1.0, -3.0], [1.0, 2.0, 0.25]])
    s = one_sided_hausdorff(q, build_bvh(v, f))
    assert (s.min, s.max, s.argmax, s.mean) == (0.25, 3.0, 1, 1.25)


def test_vertex_sampling_is_a_lower_bound() -> None:
    """A sphere 1% larger: its vertices lie 0.75 mm out, but a face centre of the inner
    sphere is farther from the outer surface than any vertex sample can show."""
    v, f = load("icosphere_s4_r75")
    outer = build_bvh(v * 1.01, f)
    s = one_sided_hausdorff(v * 1.01, build_bvh(v, f))
    assert s.max == pytest.approx(0.75, abs=1e-3)
    centres = v[f].mean(axis=1)
    assert vertex_distances(centres, outer).max() > one_sided_hausdorff(v, outer).max


# --- contract ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "labels", "match"),
    [
        ([], None, "at least one"),
        ([[1.0]], None, r"shape \(n,\)"),
        ([1.0, math.nan], None, "finite"),
        ([1.0, 2.0], [0], "one integer per value"),
        ([1.0, 2.0], [0.5, 1.5], "one integer per value"),
    ],
)
def test_bad_fields_are_contract_errors(values: Any, labels: Any, match: str) -> None:
    with pytest.raises(KernelContractError, match=match):
        field_stats(values, labels)


def test_bad_points_or_empty_surface_are_contract_errors() -> None:
    v = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    bvh = build_bvh(v, np.array([[0, 1, 2]], np.int32))
    with pytest.raises(KernelContractError, match="finite"):
        vertex_distances([[0.0, math.inf, 0.0]], bvh)
    with pytest.raises(KernelContractError, match="at least one face"):
        vertex_distances([[0.0, 0.0, 0.0]], build_bvh(v, np.zeros((0, 3), np.int32)))
    with pytest.raises(KernelContractError, match="at least one value"):
        one_sided_hausdorff(np.zeros((0, 3)), bvh)
