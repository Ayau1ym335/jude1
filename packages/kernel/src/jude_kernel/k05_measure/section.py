"""FN-KMS-01 Plane section to contours (ALG-23; FR-040, FR-047, FR-173, FR-051).

Intersects a mesh with the plane {x : n̂·(x - p₀) = 0} and returns its contours: closed
polylines on a closed mesh, open ones where the section leaves through a boundary.

1. **Signed distances and tie rule (FN-KMS-01.1).** d_i = n̂·(v_i - p₀), computed once per
   vertex. A vertex is positive when d_i ≥ 0: d = 0 counts as positive. This is a symbolic
   infinitesimal shift along +n̂; no geometry moves. Because the sign is per vertex, every
   face and edge sees the same classification, so the contours are topologically consistent.
2. **Edge crossings (FN-KMS-01.2).** An edge whose ends have different signs is crossed,
   exactly once. Its point x = v_a + t (v_b - v_a), with t = d_a / (d_a - d_b), is computed
   once per undirected edge (a < b), so the two faces of the edge share it bit for bit.
   d_a - d_b ≠ 0 by construction. A vertex on the plane gives t = 0, so the point is that
   vertex exactly.
3. **Segment chaining (FN-KMS-01.3).** Each crossed face joins its two crossed edges.
   Segments are chained through shared edges into closed contours, or into open polylines
   that end on boundary edges.
4. **Order.**
   - a closed contour starts at its smallest edge key and runs counter-clockwise about n̂;
   - an open one starts at whichever end has the smaller edge key;
   - contours are listed by their start edge key.

**Points through a vertex.** Each crossed edge gives exactly one point and appears exactly
once. Where the plane passes through a vertex, several distinct edges end at that vertex, so
their points coincide. They are kept, each with its source edge key: this matches the exact
T14 oracle, by the user's decision of 2026-11-30. Zero-length steps add nothing to a length.

Plane coordinates. With ``axes = (ê₁, ê₂)`` from the caller (the projected frame axes), each
point also gets its coordinates ((x - p₀)·ê₁, (x - p₀)·ê₂).
"""

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.exact_order import dot3


@dataclass(frozen=True)
class Contour:
    closed: bool
    points: NDArray[np.float64]  # (k, 3), mm, in the mesh's frame
    edges: NDArray[np.int64]  # (k, 2) source edge (a, b), a < b, one per point
    plane_points: NDArray[np.float64] | None  # (k, 2) in (ê₁, ê₂), when axes were given

    @property
    def length_mm(self) -> float:
        p = self.points
        if self.closed and p.shape[0] > 1:
            p = np.vstack([p, p[:1]])
        return math.fsum(float(x) for x in np.linalg.norm(np.diff(p, axis=0), axis=1))


@dataclass(frozen=True)
class Section:
    contours: tuple[Contour, ...]
    crossed_edges: int
    vertices_on_plane: int

    def as_json(self) -> dict[str, Any]:
        def pts(c: Contour) -> list[list[float]]:
            src = c.plane_points if c.plane_points is not None else c.points
            return [[float(x) for x in row] for row in src]

        return {
            "closed": [pts(c) for c in self.contours if c.closed],
            "open": [pts(c) for c in self.contours if not c.closed],
            "points_3d": [[[float(x) for x in r] for r in c.points] for c in self.contours],
            "lengths_mm": [c.length_mm for c in self.contours],
            "crossed_edges": self.crossed_edges,
            "vertices_on_plane": self.vertices_on_plane,
        }


def _vec(value: Any, name: str) -> NDArray[np.float64]:
    a = np.asarray(value, dtype=np.float64).reshape(-1)
    if a.shape != (3,) or not np.all(np.isfinite(a)):
        raise KernelContractError(f"{name}: three finite numbers required")
    return a


def plane_section(
    V: Any,  # noqa: N803 - DS-01
    F: Any,  # noqa: N803
    *,
    point: Any,
    normal: Any,
    axes: tuple[Any, Any] | None = None,
) -> Section:
    """FN-KMS-01: the contours of (V, F) cut by the plane through ``point`` normal to ``normal``."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    if f.size and (f.dtype.kind not in "iu" or int(f.min()) < 0 or int(f.max()) >= v.shape[0]):
        raise KernelContractError("F: integer indices within 0..n-1 required")
    p0, n = _vec(point, "point"), _vec(normal, "normal")
    if not np.any(n):
        raise KernelContractError("normal: a non-zero vector required")
    basis = None if axes is None else (_vec(axes[0], "axes[0]"), _vec(axes[1], "axes[1]"))

    d = dot3(v - p0, n)  # one value per vertex; fixed order, no BLAS (TD-19)
    pos = d >= 0  # tie rule: d = 0 counts as positive
    f = f.astype(np.int64)
    a = f.reshape(-1)
    b = np.roll(f, -1, axis=1).reshape(-1)
    crossed = pos[a] != pos[b]
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    keys = np.unique(np.stack([lo[crossed], hi[crossed]], axis=1), axis=0)
    t = d[keys[:, 0]] / (d[keys[:, 0]] - d[keys[:, 1]])
    xs = v[keys[:, 0]] + t[:, None] * (v[keys[:, 1]] - v[keys[:, 0]])
    index = {(int(x), int(y)): i for i, (x, y) in enumerate(keys.tolist())}

    links: dict[int, list[int]] = {}
    segments: list[tuple[int, int]] = []
    for face, row in enumerate(crossed.reshape(-1, 3).tolist()):
        if not any(row):
            continue
        ends = [index[(int(lo[3 * face + k]), int(hi[3 * face + k]))] for k in range(3) if row[k]]
        segments.append((ends[0], ends[1]))
        for e in ends:
            links.setdefault(e, []).append(len(segments) - 1)

    used = [False] * len(segments)
    chains: list[tuple[list[int], bool]] = []
    for e0 in range(keys.shape[0]):  # edge keys are sorted: start at the smallest unused one
        if not any(not used[s] for s in links.get(e0, [])):
            continue
        # an open chain is walked from one of its ends; a cycle from e0 itself
        end = _open_end(e0, links, segments, used)
        chain, closed = _walk(e0 if end is None else end, links, segments, used)
        chains.append((chain, closed))

    contours = []
    for chain, closed in chains:
        if closed:
            k = chain.index(min(chain))
            chain = chain[k:] + chain[:k]
            pts = xs[chain]
            area = float(dot3(np.cross(pts, np.roll(pts, -1, axis=0)), n).sum())
            if area < 0:  # counter-clockwise about n̂, still starting at the smallest key
                chain = [chain[0], *chain[:0:-1]]
        elif chain[-1] < chain[0]:
            chain = chain[::-1]
        pts = xs[chain]
        plane = None if basis is None else np.stack([dot3(pts - p0, basis[0]),
                                                     dot3(pts - p0, basis[1])], axis=1)  # fmt: skip
        contours.append(Contour(closed, pts, keys[chain], plane))
    contours.sort(key=lambda c: (int(c.edges[0, 0]), int(c.edges[0, 1])))
    return Section(tuple(contours), int(keys.shape[0]), int(np.sum(d == 0)))


def _open_end(e0: int, links: dict[int, list[int]], segments: list[tuple[int, int]],
              used: list[bool]) -> int | None:  # fmt: skip
    """Walk from e0 along unused segments; the boundary edge reached first, else None (cycle)."""
    prev_seg, cur = -1, e0
    seen = {e0}
    while True:
        nxt = [s for s in links[cur] if s != prev_seg and not used[s]]
        if not nxt:
            return cur if len(links[cur]) == 1 else None
        s = nxt[0]
        a, b = segments[s]
        cur, prev_seg = (b if a == cur else a), s
        if cur in seen:
            return None
        seen.add(cur)


def _walk(start: int, links: dict[int, list[int]], segments: list[tuple[int, int]],
          used: list[bool]) -> tuple[list[int], bool]:  # fmt: skip
    chain, cur = [start], start
    while True:
        nxt = [s for s in links[cur] if not used[s]]
        if not nxt:
            return chain, False
        s = nxt[0]
        used[s] = True
        a, b = segments[s]
        cur = b if a == cur else a
        if cur == start:
            return chain, True
        chain.append(cur)
