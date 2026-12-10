"""FN-KVL-01 Edge topology, boundary loops and non-manifold elements (ALG-07; FR-013, FR-080).

Boundary and manifoldness metrics of an indexed mesh, computed from edge incidence alone. The
counts are combinatorial and exact; perimeters carry only float64 rounding.

1. **Edge incidence.** Each face (a, b, c) gives the half-edges a→b, b→c, c→a. The undirected
   key of a half-edge is (min, max). Sorting the keys counts the faces on each edge:
   c = 1 is a boundary edge, c = 2 an interior edge, c > 2 a non-manifold edge.
2. **Boundary loops.** The boundary half-edges (those of the c = 1 edges, in their face's
   direction) are linked head to tail:
   - each trace starts at the smallest unused start vertex;
   - where a vertex has several unused outgoing boundary half-edges (a bow-tie, or loops
     touching at a vertex), the one to the smallest next vertex id is taken, so loops split
     deterministically there;
   - a trace that cannot return to its start (inconsistently oriented faces around a hole)
     is kept as an open chain (``closed`` = False) and its perimeter has no closing segment;
   - perimeter = Σ ‖v_{k+1} - v_k‖₂ over the loop.
3. **Non-manifold vertices.** The faces around a vertex form more than one edge-connected
   fan. Fans come from a union-find over face corners: two corners of the same vertex are
   joined when their faces share an edge at that vertex. A bow-tie on the boundary is
   therefore counted once, as a vertex.
4. **Report.**
   - counts, and the loops sorted by perimeter (descending, ties by loop start vertex), each
     with id, vertex count, perimeter, centroid and ``closed``;
   - the longest perimeter;
   - the Euler characteristic χ = V - E + F over the referenced vertices;
   - the isolated (unreferenced) vertices, reported and not removed;
   - up to 100 sample ids of the non-manifold edges and vertices.

A face with a repeated vertex index (``[a, a, b]``) has no edge structure: its half-edges
would be self-loops, or would add phantom incidences to a real edge. Such faces are left out
of the analysis and counted in ``index_degenerate_faces``; FN-KVL-02 reports them. A face with
three distinct but collinear vertices is combinatorially valid and is included.
"""

from dataclasses import dataclass, field
import math
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.jit import kernel_jit

MAX_SAMPLES: Final = 100


@dataclass(frozen=True)
class BoundaryLoop:
    id: int
    vertices: tuple[int, ...]  # in tracing order, the start vertex first
    perimeter_mm: float
    centroid: tuple[float, float, float]
    closed: bool

    def as_json(self) -> dict[str, Any]:
        return {"id": self.id, "n_vertices": len(self.vertices),
                "perimeter_mm": self.perimeter_mm, "centroid": list(self.centroid),
                "closed": self.closed}  # fmt: skip


@dataclass(frozen=True)
class TopologyReport:
    n_edges: int
    boundary_edges: int
    non_manifold_edges: int
    non_manifold_vertices: int
    isolated_vertices: int
    euler_characteristic: int
    loops: tuple[BoundaryLoop, ...]
    index_degenerate_faces: int = 0  # faces with a repeated vertex index, left out
    non_manifold_edge_samples: tuple[tuple[int, int], ...] = field(default=())
    non_manifold_vertex_samples: tuple[int, ...] = field(default=())

    @property
    def longest_loop_mm(self) -> float | None:
        return self.loops[0].perimeter_mm if self.loops else None

    def as_json(self) -> dict[str, Any]:
        return {
            "boundary_edges": self.boundary_edges,
            "boundary_loops": [loop.as_json() for loop in self.loops],
            "longest_loop_mm": self.longest_loop_mm,
            "non_manifold_edges": self.non_manifold_edges,
            "non_manifold_vertices": self.non_manifold_vertices,
            "isolated_vertices": self.isolated_vertices,
            "euler_characteristic": self.euler_characteristic,
            "index_degenerate_faces": self.index_degenerate_faces,
        }


@kernel_jit
def _find(parent: Any, x: int) -> int:
    root = x
    while parent[root] != root:
        root = parent[root]
    while parent[x] != root:  # path compression
        parent[x], x = root, parent[x]
    return root


@kernel_jit
def _join_fans(order: Any, keys: Any, corner_hi: Any, corner_lo: Any, parent: Any) -> None:
    """Union the corners of an edge's lower vertex (and of its upper one) across its faces."""
    n = order.shape[0]
    i = 0
    while i < n:
        j = i + 1
        while j < n and keys[order[j]] == keys[order[i]]:
            j += 1
        h0 = order[i]
        for t in range(i + 1, j):
            h = order[t]
            for side in range(2):  # 0: the edge's lower vertex, 1: its upper vertex
                a = corner_lo[h0] if side == 0 else corner_hi[h0]
                b = corner_lo[h] if side == 0 else corner_hi[h]
                ra, rb = _find(parent, a), _find(parent, b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
        i = j


@kernel_jit
def _roots(parent: Any, out: Any) -> None:
    for c in range(parent.shape[0]):
        out[c] = _find(parent, c)


def _fan_counts(
    f: NDArray[np.int32], keys: NDArray[np.int64], n_vertices: int
) -> NDArray[np.int64]:
    m = f.shape[0]
    corner = np.arange(3 * m, dtype=np.int64).reshape(m, 3)
    a, b = f.reshape(-1), np.roll(f, -1, axis=1).reshape(-1)  # half-edge h = 3 f + k: a -> b
    ca, cb = corner.reshape(-1), np.roll(corner, -1, axis=1).reshape(-1)
    lo_is_a = a < b
    corner_lo = np.where(lo_is_a, ca, cb)  # corner of the edge's lower vertex in this face
    corner_hi = np.where(lo_is_a, cb, ca)
    parent = np.arange(3 * m, dtype=np.int64)
    order = np.argsort(keys, kind="stable")
    _join_fans(order, keys, corner_hi, corner_lo, parent)
    roots = np.empty(3 * m, dtype=np.int64)
    _roots(parent, roots)
    pairs = np.unique(np.stack([f.reshape(-1).astype(np.int64), roots], axis=1), axis=0)
    return np.bincount(pairs[:, 0], minlength=n_vertices)


def _loops(
    v: NDArray[np.float64], starts: NDArray[np.int64], ends: NDArray[np.int64]
) -> list[BoundaryLoop]:
    out: dict[int, list[int]] = {}
    for s, e in sorted(zip(starts.tolist(), ends.tolist(), strict=True)):
        out.setdefault(s, []).append(e)  # outgoing ends, ascending
    loops: list[tuple[list[int], bool]] = []
    while out:
        first = min(out)
        path, cur, closed = [first], first, False
        while True:
            nxt = out[cur].pop(0)
            if not out[cur]:
                del out[cur]
            if nxt == first:
                closed = True
                break
            path.append(nxt)
            cur = nxt
            if cur not in out:
                break  # dead end: inconsistent orientation, an open chain
        loops.append((path, closed))
    result = []
    for path, closed in loops:
        pts = v[path]
        seg = pts if not closed else np.vstack([pts, pts[:1]])
        length = math.fsum(float(x) for x in np.linalg.norm(np.diff(seg, axis=0), axis=1))
        c = pts.mean(axis=0)
        result.append((length, path, closed, (float(c[0]), float(c[1]), float(c[2]))))
    result.sort(key=lambda r: (-r[0], r[1][0]))
    return [BoundaryLoop(i, tuple(p), length, c, closed)
            for i, (length, p, closed, c) in enumerate(result)]  # fmt: skip


def edge_topology(V: Any, F: Any) -> TopologyReport:  # noqa: N803 - DS-01
    """FN-KVL-01: boundary edges and loops, non-manifold edges and vertices, Euler χ."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    if f.size and (f.dtype.kind not in "iu" or int(f.min()) < 0 or int(f.max()) >= v.shape[0]):
        raise KernelContractError("F: integer indices within 0..n-1 required")
    f = f.astype(np.int32)
    proper = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
    skipped = int(f.shape[0] - proper.sum())
    f = f[proper]  # a repeated index has no edge structure: FN-KVL-02 reports such faces
    n, m = v.shape[0], f.shape[0]
    a = f.reshape(-1).astype(np.int64)
    b = np.roll(f, -1, axis=1).reshape(-1).astype(np.int64)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    keys = lo * max(n, 1) + hi
    uniq, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    per_half = counts[inverse.reshape(-1)]
    boundary = per_half == 1
    nm_keys = uniq[counts > 2]
    fans = _fan_counts(f, keys, n) if m else np.zeros(n, np.int64)
    used = np.zeros(n, bool)
    used[a] = True
    nm_vertices = np.flatnonzero(fans > 1)
    loops = _loops(v, a[boundary], b[boundary])
    return TopologyReport(
        n_edges=int(uniq.shape[0]),
        boundary_edges=int(boundary.sum()),
        non_manifold_edges=int(nm_keys.shape[0]),
        non_manifold_vertices=int(nm_vertices.shape[0]),
        isolated_vertices=int(n - used.sum()),
        euler_characteristic=int(used.sum()) - int(uniq.shape[0]) + m,
        loops=tuple(loops),
        index_degenerate_faces=skipped,
        non_manifold_edge_samples=tuple(
            (int(k // max(n, 1)), int(k % max(n, 1))) for k in nm_keys[:MAX_SAMPLES]
        ),
        non_manifold_vertex_samples=tuple(int(x) for x in nm_vertices[:MAX_SAMPLES]),
    )


def non_manifold_vertex_mask(n_vertices: int, F: Any) -> NDArray[np.bool_]:  # noqa: N803
    """Per vertex: True on a non-manifold edge (> 2 faces), at a non-manifold fan, or in a face
    with a repeated index (the same rules as ``edge_topology``; for ops that must leave such
    places alone, FN-KOP-03)."""
    f = np.asarray(F, dtype=np.int32)
    mask = np.zeros(n_vertices, dtype=np.bool_)
    if f.shape[0] == 0:
        return mask
    proper = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
    mask[f[~proper].reshape(-1)] = True
    f = f[proper]
    if f.shape[0] == 0:
        return mask
    a = f.reshape(-1).astype(np.int64)
    b = np.roll(f, -1, axis=1).reshape(-1).astype(np.int64)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    keys = lo * max(n_vertices, 1) + hi
    uniq, counts = np.unique(keys, return_counts=True)
    bad = uniq[counts > 2]
    mask[(bad // max(n_vertices, 1)).astype(np.int64)] = True
    mask[(bad % max(n_vertices, 1)).astype(np.int64)] = True
    mask[_fan_counts(f, keys, n_vertices) > 1] = True
    return mask


def warm_up() -> None:
    """Compile (or load from cache) the union-find kernels (X-06 §6.4)."""
    edge_topology(np.eye(3), np.array([[0, 1, 2]], np.int32))
