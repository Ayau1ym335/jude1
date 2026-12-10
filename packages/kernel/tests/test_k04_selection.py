"""UT-FN-UIX-05: region selection on the full-resolution mesh (TSK-UIX-05-B; ALG-43 (a);
FR-020, FR-050, FR-179).

Completion criterion: the server-resolved face set equals a brute-force projection test. The
oracle below recomputes every face's projected centroid in plain Python floats (the same
operations in the same order, so the same doubles) and decides inside / on the boundary with
exact rational arithmetic (fractions), independently of the predicates and numba.
"""

from fractions import Fraction
from typing import Any

import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k04_anchors.selection import component_faces, project_centroids, select_in_polygon

PRIMES = (2, 3, 5, 7, 11)
IDENTITY = np.eye(4)


def halton(n: int, dims: int, skip: int = 1) -> NDArray[np.float64]:
    out = np.zeros((n, dims))
    idx = np.arange(skip, skip + n)
    for d in range(dims):
        base, f, i = PRIMES[d], 1.0, idx.copy()
        while np.any(i > 0):
            f /= base
            out[:, d] += f * (i % base)
            i //= base
    return out


def grid(n: int, z: float = 0.0, lo: float = -1.2, hi: float = 1.2) -> tuple[Any, Any]:
    """An (n x n)-cell planar grid in [lo, hi]^2 at height z, two triangles per cell."""
    t = np.linspace(lo, hi, n + 1)
    xs, ys = np.meshgrid(t, t, indexing="ij")
    V = np.column_stack([xs.ravel(), ys.ravel(), np.full(xs.size, z)])  # noqa: N806
    faces = []
    for i in range(n):
        for j in range(n):
            a, b, c, d = i * (n + 1) + j, (i + 1) * (n + 1) + j, (i + 1) * (n + 1) + j + 1, \
                i * (n + 1) + j + 1  # fmt: skip
            faces += [(a, b, c), (a, c, d)]
    return V, np.array(faces, dtype=np.int64)


def jittered(n: int) -> tuple[Any, Any]:
    V, F = grid(n)  # noqa: N806
    h = halton(V.shape[0], 3)
    return V + (h - 0.5) * np.array([0.02, 0.02, 0.5]), F


def perspective() -> NDArray[np.float64]:
    """A camera at z = 3 looking down -z, 60 degree field of view (row-major)."""
    f = 1.0 / np.tan(np.pi / 6)
    near, far = 0.1, 10.0
    proj = np.array([[f, 0, 0, 0], [0, f, 0, 0],
                     [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)],
                     [0, 0, -1, 0]])  # fmt: skip
    view = np.eye(4)
    view[2, 3] = -3.0
    out = np.zeros((4, 4))
    for i in range(4):  # explicit product (no BLAS in kernel tests)
        for j in range(4):
            out[i, j] = sum(proj[i, k] * view[k, j] for k in range(4))
    return out


def brute_force(V: Any, F: Any, m: Any, polygon: Any) -> list[int]:  # noqa: N803
    poly = [(Fraction(float(x)), Fraction(float(y))) for x, y in polygon]
    k = len(poly)
    out = []
    for fid, (i, j, q) in enumerate(F):
        a, b, c = V[i], V[j], V[q]
        cen = [(float(a[d]) + float(b[d]) + float(c[d])) / 3.0 for d in range(3)]
        x, y, w = ((float(m[r, 0]) * cen[0] + float(m[r, 1]) * cen[1] + float(m[r, 2]) * cen[2]
                    + float(m[r, 3])) for r in (0, 1, 3))  # fmt: skip
        if not w > 0.0:
            continue
        p = (Fraction(x / w), Fraction(y / w))
        inside, boundary = False, False
        for e in range(k):
            (ax, ay), (bx, by) = poly[e], poly[(e + 1) % k]
            cross = (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)
            if cross == 0 and min(ax, bx) <= p[0] <= max(ax, bx) and min(ay, by) <= p[1] <= max(
                    ay, by):  # fmt: skip
                boundary = True
                break
            if (ay > p[1]) != (by > p[1]):
                x_cross = ax + (p[1] - ay) * (bx - ax) / (by - ay)
                if x_cross > p[0]:
                    inside = not inside
        if boundary or inside:
            out.append(fid)
    return out


SQUARE = [(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]
BOWTIE = [(-0.6, -0.6), (0.6, 0.6), (0.6, -0.6), (-0.6, 0.6)]  # self-crossing lasso
CONCAVE = [(-0.8, -0.8), (0.8, -0.8), (0.8, 0.8), (0.0, 0.0), (-0.8, 0.8)]
STAR = [(np.cos(t) * (0.9 if i % 2 == 0 else 0.35), np.sin(t) * (0.9 if i % 2 == 0 else 0.35))
        for i, t in enumerate(np.linspace(0, 2 * np.pi, 15)[:-1])]  # fmt: skip


@pytest.mark.parametrize(
    "polygon", [SQUARE, BOWTIE, CONCAVE, STAR], ids=["square", "bowtie", "concave", "star"]
)
@pytest.mark.parametrize("camera", ["identity", "perspective"])
def test_completion_criterion_equals_the_brute_force_projection(polygon: Any, camera: str) -> None:
    V, F = jittered(24)  # noqa: N806
    m = IDENTITY if camera == "identity" else perspective()
    got = select_in_polygon(V, F, m, polygon)
    assert got.tolist() == brute_force(V, F, m, polygon)
    assert got.dtype == np.int64 and np.all(np.diff(got) > 0)


def test_centroids_exactly_on_the_boundary_are_inside() -> None:
    # A unit grid where many centroids land exactly on x = 0 or on the polygon's corners.
    V, F = grid(6, lo=-1.0, hi=1.0)  # noqa: N806
    x, y, _ = project_centroids(V, F, IDENTITY)
    on = [(float(a), float(b)) for a, b in zip(x, y, strict=True)]
    polygon = [(-1.0, -1.0), (0.0, -1.0), on[0], (0.0, 1.0), (-1.0, 1.0)]
    got = select_in_polygon(V, F, IDENTITY, polygon).tolist()
    assert got == brute_force(V, F, IDENTITY, polygon)
    assert 0 in got  # the vertex that is a centroid


def test_the_polygon_start_and_direction_do_not_matter() -> None:
    V, F = jittered(20)  # noqa: N806
    base = select_in_polygon(V, F, perspective(), STAR).tolist()
    for start in (1, 5, 13):
        rolled = STAR[start:] + STAR[:start]
        assert select_in_polygon(V, F, perspective(), rolled).tolist() == base
        assert select_in_polygon(V, F, perspective(), rolled[::-1]).tolist() == base


def test_faces_behind_the_camera_are_never_selected() -> None:
    V, F = grid(4, z=5.0)  # noqa: N806 - beyond the camera at z = 3
    full = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]
    assert select_in_polygon(V, F, perspective(), full).tolist() == []
    _, _, front = project_centroids(V, F, perspective())
    assert not front.any()


def test_an_empty_selection_is_a_valid_answer() -> None:
    V, F = grid(4)  # noqa: N806
    tiny = [(0.9, 0.9), (0.95, 0.9), (0.95, 0.95)]
    assert select_in_polygon(V, F, IDENTITY, tiny).tolist() == brute_force(V, F, IDENTITY, tiny)


def test_deterministic() -> None:
    V, F = jittered(16)  # noqa: N806
    a = select_in_polygon(V, F, perspective(), CONCAVE)
    b = select_in_polygon(V.copy(), F.copy(), perspective(), list(CONCAVE))
    assert a.tobytes() == b.tobytes()


def test_component_pick_selects_the_whole_component() -> None:
    V1, F1 = grid(3)  # noqa: N806
    V2, F2 = grid(2, z=1.0)  # noqa: N806
    V = np.vstack([V1, V2])  # noqa: N806
    F = np.vstack([F1, F2 + V1.shape[0]])  # noqa: N806
    first = list(range(F1.shape[0]))
    second = list(range(F1.shape[0], F.shape[0]))
    assert component_faces(V, F, 0).tolist() == first
    assert component_faces(V, F, F.shape[0] - 1).tolist() == second
    assert component_faces(V, F, np.int64(5)).tolist() == first


@pytest.mark.parametrize(
    ("args", "match"),
    [((SQUARE[:2],), "3.."), (([(0, 0), (2, 0), (0, 1)],), r"\[-1, 1\]"),
     (([(0, 0), (np.nan, 0), (0, 1)],), "finite"), (([0, 1, 2],), "shape")],
)  # fmt: skip
def test_contract_errors(args: tuple[Any, ...], match: str) -> None:
    V, F = grid(2)  # noqa: N806
    with pytest.raises(KernelContractError, match=match):
        select_in_polygon(V, F, IDENTITY, *args)
    with pytest.raises(KernelContractError, match="view_projection"):
        select_in_polygon(V, F, np.eye(3), SQUARE)
    with pytest.raises(KernelContractError, match="F:"):
        select_in_polygon(V, np.array([[0, 1, 99]]), IDENTITY, SQUARE)
    for bad in (-1, F.shape[0], True, 1.0):
        with pytest.raises(KernelContractError, match="face_id"):
            component_faces(V, F, bad)  # type: ignore[arg-type]
