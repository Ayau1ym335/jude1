"""ALG-25 Polygon simplicity test and ear-clipping triangulation, exact (shared by FN-KOP-06
base closure and FN-KIO-03 OBJ import).

All decisions use exact ``orient2d_nb`` on the given doubles; no tolerance.

- ``plane_basis(n̂)``: a deterministic orthonormal (ê₁, ê₂) with ê₁ x ê₂ = n̂, to project a
  planar (or nearly planar) polygon into 2D.
- ``_simple_polygon(x, y)``: SIMPLE, NOT_SIMPLE or DOMAIN (a coordinate outside the exact
  domain of the predicates). Simple: no zero-length step, no fold back, and no two
  non-adjacent segments meet (O(k²) brute force with bounding-box rejection).
- ``triangulate_polygon(x, y)``: ear clipping without Steiner points of a simple polygon in
  either orientation: k - 2 triangles, the smallest-index strictly convex ear whose closed
  triangle holds no other vertex first, each triangle wound like the polygon.
"""

import math
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.jit import kernel_jit
from jude_kernel.shared.predicates import OUT_OF_DOMAIN, orient2d_nb

SIMPLE: Final = 0
NOT_SIMPLE: Final = 1
DOMAIN: Final = 2  # a plane coordinate outside the predicates' exact domain


def plane_basis(n: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Orthonormal (ê₁, ê₂) of the plane with ê₁ x ê₂ = n̂; deterministic from n̂ alone."""
    k = int(np.argmin(np.abs(n)))  # the axis least aligned with n̂ (first on ties)
    a = np.zeros(3)
    a[k] = 1.0
    e1 = a - float(n[k]) * n
    e1 = e1 / math.sqrt(math.fsum(float(x) * float(x) for x in e1))
    e2 = np.cross(n, e1)
    return e1, e2


# --- exact 2D polygon kernels (ALG-25) -------------------------------------------------------


@kernel_jit
def _on_segment(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> bool:
    """r lies within the bounding box of segment pq (call only when p, q, r are collinear)."""
    return min(px, qx) <= rx <= max(px, qx) and min(py, qy) <= ry <= max(py, qy)


@kernel_jit
def _simple_polygon(x: Any, y: Any) -> int:
    """SIMPLE, NOT_SIMPLE or DOMAIN for the closed polygon (x_i, y_i), i = 0..k-1."""
    k = x.shape[0]
    if k < 3:
        return NOT_SIMPLE
    for i in range(k):  # zero-length steps and folds back onto the previous step
        j, h = (i + 1) % k, (i + k - 1) % k
        if x[i] == x[j] and y[i] == y[j]:
            return NOT_SIMPLE
        o = orient2d_nb(x[h], y[h], x[i], y[i], x[j], y[j])
        if o == OUT_OF_DOMAIN:
            return DOMAIN
        if o == 0:  # collinear neighbours: the polygon must go on, not turn back
            if x[h] != x[i]:
                back = (x[j] - x[i] > 0) == (x[h] - x[i] > 0)
            else:
                back = (y[j] - y[i] > 0) == (y[h] - y[i] > 0)
            if back:
                return NOT_SIMPLE
    for i in range(k):
        i2 = (i + 1) % k
        lo_x, hi_x = min(x[i], x[i2]), max(x[i], x[i2])
        lo_y, hi_y = min(y[i], y[i2]), max(y[i], y[i2])
        for j in range(i + 2, k):
            if i == 0 and j == k - 1:
                continue  # neighbours through vertex 0
            j2 = (j + 1) % k
            if (max(x[j], x[j2]) < lo_x or min(x[j], x[j2]) > hi_x
                    or max(y[j], y[j2]) < lo_y or min(y[j], y[j2]) > hi_y):  # fmt: skip
                continue
            o1 = orient2d_nb(x[i], y[i], x[i2], y[i2], x[j], y[j])
            o2 = orient2d_nb(x[i], y[i], x[i2], y[i2], x[j2], y[j2])
            o3 = orient2d_nb(x[j], y[j], x[j2], y[j2], x[i], y[i])
            o4 = orient2d_nb(x[j], y[j], x[j2], y[j2], x[i2], y[i2])
            if OUT_OF_DOMAIN in (o1, o2, o3, o4):
                return DOMAIN
            if o1 * o2 < 0 and o3 * o4 < 0:
                return NOT_SIMPLE
            if o1 == 0 and _on_segment(x[i], y[i], x[i2], y[i2], x[j], y[j]):
                return NOT_SIMPLE
            if o2 == 0 and _on_segment(x[i], y[i], x[i2], y[i2], x[j2], y[j2]):
                return NOT_SIMPLE
            if o3 == 0 and _on_segment(x[j], y[j], x[j2], y[j2], x[i], y[i]):
                return NOT_SIMPLE
            if o4 == 0 and _on_segment(x[j], y[j], x[j2], y[j2], x[i2], y[i2]):
                return NOT_SIMPLE
    return SIMPLE


@kernel_jit
def _is_ear(x: Any, y: Any, prev: Any, nxt: Any, active: Any, i: int) -> int:
    """1 when vertex i is a strictly convex ear, 0 when not, OUT_OF_DOMAIN on a domain miss."""
    a, c = prev[i], nxt[i]
    o = orient2d_nb(x[a], y[a], x[i], y[i], x[c], y[c])
    if o == OUT_OF_DOMAIN:
        return OUT_OF_DOMAIN
    if o <= 0:
        return 0
    for j in range(x.shape[0]):
        if not active[j] or j == a or j == i or j == c:
            continue
        s1 = orient2d_nb(x[a], y[a], x[i], y[i], x[j], y[j])
        s2 = orient2d_nb(x[i], y[i], x[c], y[c], x[j], y[j])
        s3 = orient2d_nb(x[c], y[c], x[a], y[a], x[j], y[j])
        if OUT_OF_DOMAIN in (s1, s2, s3):
            return OUT_OF_DOMAIN
        if s1 >= 0 and s2 >= 0 and s3 >= 0:
            return 0  # j lies in the closed triangle
    return 1


@kernel_jit
def _ear_clip(x: Any, y: Any, out: Any) -> int:
    """Triangulate the simple CCW polygon into ``out`` (k-2, 3). 0 ok, 1 stuck, 2 domain."""
    k = x.shape[0]
    prev = np.empty(k, np.int64)
    nxt = np.empty(k, np.int64)
    active = np.ones(k, np.bool_)
    ear = np.zeros(k, np.bool_)
    for i in range(k):
        prev[i] = (i + k - 1) % k
        nxt[i] = (i + 1) % k
    for i in range(k):
        e = _is_ear(x, y, prev, nxt, active, i)
        if e == OUT_OF_DOMAIN:
            return 2
        ear[i] = e == 1
    left, t = k, 0
    while left > 3:
        found = -1
        for i in range(k):  # the smallest-index ear (deterministic)
            if active[i] and ear[i]:
                found = i
                break
        if found < 0:
            return 1
        a, c = prev[found], nxt[found]
        out[t, 0], out[t, 1], out[t, 2] = a, found, c
        t += 1
        active[found] = False
        ear[found] = False
        nxt[a], prev[c] = c, a
        left -= 1
        for j in (a, c):
            e = _is_ear(x, y, prev, nxt, active, j)
            if e == OUT_OF_DOMAIN:
                return 2
            ear[j] = e == 1
    for i in range(k):
        if active[i]:
            out[t, 0], out[t, 1], out[t, 2] = i, nxt[i], nxt[nxt[i]]
            break
    return 0


def triangulate_polygon(x: NDArray[np.float64], y: NDArray[np.float64]) -> NDArray[np.int64]:
    """ALG-25 for a simple polygon in either orientation: k - 2 triangles over its indices,
    each wound like the polygon (so they share its traversal direction)."""
    k = x.shape[0]
    low = min(range(k), key=lambda i: (float(x[i]), float(y[i])))  # an extreme (convex) vertex
    h, j = (low + k - 1) % k, (low + 1) % k
    turn = orient2d_nb(x[h], y[h], x[low], y[low], x[j], y[j])
    if turn == OUT_OF_DOMAIN:
        raise KernelContractError("polygon: a plane coordinate is outside the exact domain")
    order = np.arange(k) if turn > 0 else np.arange(k)[::-1].copy()
    tris = np.empty((k - 2, 3), np.int64)
    status = _ear_clip(np.ascontiguousarray(x[order]), np.ascontiguousarray(y[order]), tris)
    if status == 2:
        raise KernelContractError("polygon: a plane coordinate is outside the exact domain")
    if status == 1:  # pragma: no cover - two-ears theorem: a simple polygon always has an ear
        raise KernelContractError("polygon: no ear found in a simple polygon")
    tris = order[tris]
    return tris if turn > 0 else tris[:, ::-1].copy()


def warm_up() -> None:
    """Compile (or load from cache) the polygon kernels (X-06 §6.4)."""
    x = np.array([0.0, 2.0, 2.0, 1.0, 0.0])
    y = np.array([0.0, 0.0, 2.0, 1.0, 2.0])
    _simple_polygon(x, y)
    triangulate_polygon(x, y)
