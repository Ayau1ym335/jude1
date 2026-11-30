"""FN-KVL-05 Self-intersection detection (ALG-11; FR-171, FR-080, FR-013; TD-02, TD-04, TD-05).

Counts the pairs of triangles that intersect improperly: input ghost layers that cross, folds
after an operation, duplicate faces. The answer uses exact signs only: no epsilon, so a ghost
layer offset by one ulp is still classified correctly.

**Semantics** (the CGAL PMP ``self_intersections`` convention, the CI oracle of TSK-OPS-07-C).
Triangles are closed sets. A pair (i, j) is counted when the triangles meet anywhere except
where the mesh connects them:

| shared vertices | counted when |
|---|---|
| 0 | they touch or cross anywhere (a touching edge or vertex counts) |
| 1 (s) | they meet anywhere other than s: the opposite edge of either crosses the other |
| 2 (edge u-v) | they are coplanar and both apexes lie on the same side of u-v (a fold) |
| 3 | always (a duplicate face) |

Shared means the same vertex **index**. FN-KIO-05 has already merged exactly equal points.

**Steps:**
1. **Broad phase (FN-KVL-05.1):** the shared deterministic BVH (XC-SHR-02) gives every pair
   i < j whose closed boxes overlap, sorted.
2. **Adjacent pairs (FN-KVL-05.2):** classified by their shared vertex indices, as in the
   table.
3. **Exact narrow phase (FN-KVL-05.3):** a segment-triangle test from exact orient3d signs.
   Segment pq meets the closed triangle abc iff p and q are not strictly on one side of the
   plane, and the line pq passes the triangle: the three signs of orient3d(p, q, edge) never
   disagree. A segment lying in the plane uses exact orient2d on the axis projection in which
   the triangle is non-degenerate. Two triangles meet iff an edge of one meets the other.
4. **Incremental mode (FN-KVL-05.4):** with ``faces``, only pairs that contain one of those
   faces are tested. Their candidates come from BVH box queries, so after a local edit only
   the moved faces are re-checked.
5. **Result:** the count, the sorted pair list and up to 100 samples (the face ids and the
   centroid of the six vertices) for display.

**Exactness:**
- Every predicate argument is a mesh vertex.
- The numba path uses Shewchuk's predicates (XC-SHR-01), which are exact inside their domain
  (0 or 2^-200 ≤ |x| ≤ 2^200).
- A pair with a vertex outside that domain is decided by a second, independent exact method
  in rational arithmetic (``fractions``): the Möller interval test on the planes' common line.
  The tests compare both methods on every fixture.
- Degenerate faces (zero area) are not tested. They are counted in ``degenerate_faces`` and
  reported by FN-KVL-02 (the oracle requires non-degenerate faces too).

**Work budget.** The kernel has no clock, so the time budget is a work budget: ``max_pairs``,
the deployment's cap on candidate pairs, with no default. More candidates than the cap gives
``SELF_INTERSECTION_TIMEOUT``, and the result is never reported as 0.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.bvh import build_bvh
from jude_kernel.shared.jit import kernel_jit
from jude_kernel.shared.predicates import DOMAIN_MAX, DOMAIN_MIN, orient2d_nb, orient3d_nb

SELF_INTERSECTION_TIMEOUT: Final = "SELF_INTERSECTION_TIMEOUT"
MAX_SAMPLES: Final = 100
NO = 0
YES = 1
UNDECIDED = 2  # a vertex outside the predicates' exact domain: decided in rationals


# --- exact signs on vertex indices (numba) -------------------------------------------------------


@kernel_jit
def _o3(V: Any, a: int, b: int, c: int, d: int) -> int:  # noqa: N803
    return orient3d_nb(V[a, 0], V[a, 1], V[a, 2], V[b, 0], V[b, 1], V[b, 2],
                       V[c, 0], V[c, 1], V[c, 2], V[d, 0], V[d, 1], V[d, 2])  # fmt: skip


@kernel_jit
def _o2(V: Any, a: int, b: int, c: int, k: int) -> int:  # noqa: N803
    """orient2d of the projection that drops axis k (keeps axes k+1, k+2 in cyclic order)."""
    x, y = (k + 1) % 3, (k + 2) % 3
    return orient2d_nb(V[a, x], V[a, y], V[b, x], V[b, y], V[c, x], V[c, y])


@kernel_jit
def _projection_axis(V: Any, a: int, b: int, c: int) -> int:  # noqa: N803
    """An axis whose projection keeps triangle abc non-degenerate; -1 for a degenerate face."""
    for k in range(3):
        if _o2(V, a, b, c, k) != 0:
            return k
    return -1


@kernel_jit
def _within(V: Any, p: int, q: int, r: int, k: int) -> bool:  # noqa: N803
    """Collinear r lies on the closed segment pq (coordinate ranges on the kept axes)."""
    for axis in ((k + 1) % 3, (k + 2) % 3):
        lo, hi = min(V[p, axis], V[q, axis]), max(V[p, axis], V[q, axis])
        if V[r, axis] < lo or V[r, axis] > hi:
            return False
    return True


@kernel_jit
def _segments_2d(V: Any, p: int, q: int, r: int, s: int, k: int) -> bool:  # noqa: N803
    """Closed segments pq and rs meet (coplanar, projected on axis k)."""
    d1, d2 = _o2(V, p, q, r, k), _o2(V, p, q, s, k)
    d3, d4 = _o2(V, r, s, p, k), _o2(V, r, s, q, k)
    if d1 * d2 < 0 and d3 * d4 < 0:
        return True
    return (
        (d1 == 0 and _within(V, p, q, r, k))
        or (d2 == 0 and _within(V, p, q, s, k))
        or (d3 == 0 and _within(V, r, s, p, k))
        or (d4 == 0 and _within(V, r, s, q, k))
    )


@kernel_jit
def _point_in_triangle_2d(V: Any, p: int, a: int, b: int, c: int, k: int) -> bool:  # noqa: N803
    t = _o2(V, a, b, c, k)
    return (_o2(V, a, b, p, k) * t >= 0 and _o2(V, b, c, p, k) * t >= 0
            and _o2(V, c, a, p, k) * t >= 0)  # fmt: skip


@kernel_jit
def _segment_triangle_2d(V: Any, p: int, q: int, a: int, b: int, c: int, k: int) -> bool:  # noqa: N803
    if _point_in_triangle_2d(V, p, a, b, c, k) or _point_in_triangle_2d(V, q, a, b, c, k):
        return True
    return (_segments_2d(V, p, q, a, b, k) or _segments_2d(V, p, q, b, c, k)
            or _segments_2d(V, p, q, c, a, k))  # fmt: skip


@kernel_jit
def _segment_triangle(V: Any, p: int, q: int, a: int, b: int, c: int, k: int) -> bool:  # noqa: N803
    """Closed segment pq meets closed triangle abc (k: its projection axis)."""
    op, oq = _o3(V, a, b, c, p), _o3(V, a, b, c, q)
    if op * oq > 0:
        return False
    if op == 0 and oq == 0:
        return _segment_triangle_2d(V, p, q, a, b, c, k)
    s1, s2, s3 = _o3(V, p, q, a, b), _o3(V, p, q, b, c), _o3(V, p, q, c, a)
    return not ((s1 > 0 or s2 > 0 or s3 > 0) and (s1 < 0 or s2 < 0 or s3 < 0))


@kernel_jit
def _pair(V: Any, F: Any, axis: Any, i: int, j: int) -> bool:  # noqa: N803
    """FN-KVL-05.2 / .3: the improper-intersection rule of the module docstring."""
    a = (F[i, 0], F[i, 1], F[i, 2])
    b = (F[j, 0], F[j, 1], F[j, 2])
    shared = 0
    for x in a:
        if x == b[0] or x == b[1] or x == b[2]:
            shared += 1
    ka, kb = axis[i], axis[j]
    if shared == 3:
        return True
    if shared == 2:
        u = v = oa = ob = -1
        for x in a:
            if x == b[0] or x == b[1] or x == b[2]:
                if u < 0:
                    u = x
                else:
                    v = x
            else:
                oa = x
        for x in b:
            if x != u and x != v:
                ob = x
        if _o3(V, u, v, oa, ob) != 0:
            return False  # two planes meet only along the shared edge
        return _o2(V, u, v, oa, ka) * _o2(V, u, v, ob, ka) > 0
    if shared == 1:
        s = -1
        for x in a:
            if x == b[0] or x == b[1] or x == b[2]:
                s = x
        ea = [x for x in a if x != s]
        eb = [x for x in b if x != s]
        return (_segment_triangle(V, ea[0], ea[1], b[0], b[1], b[2], kb)
                or _segment_triangle(V, eb[0], eb[1], a[0], a[1], a[2], ka))  # fmt: skip
    for e in range(3):
        if _segment_triangle(V, a[e], a[(e + 1) % 3], b[0], b[1], b[2], kb):
            return True
        if _segment_triangle(V, b[e], b[(e + 1) % 3], a[0], a[1], a[2], ka):
            return True
    return False


@kernel_jit
def _narrow(V: Any, F: Any, axis: Any, outside: Any, pairs: Any, out: Any) -> None:  # noqa: N803
    for n in range(pairs.shape[0]):
        i, j = pairs[n, 0], pairs[n, 1]
        if axis[i] < 0 or axis[j] < 0:
            out[n] = NO  # degenerate faces are FN-KVL-02's report
            continue
        hit = False
        for c in range(3):
            if outside[F[i, c]] or outside[F[j, c]]:
                hit = True
        if hit:
            out[n] = UNDECIDED
        else:
            out[n] = YES if _pair(V, F, axis, i, j) else NO


@kernel_jit
def _axes(V: Any, F: Any, out: Any) -> None:  # noqa: N803
    for i in range(F.shape[0]):
        out[i] = _projection_axis(V, F[i, 0], F[i, 1], F[i, 2])


# --- the independent rational method (Möller interval test, fractions) ---------------------------

Q = tuple[Fraction, Fraction, Fraction]


def _sub(p: Q, q: Q) -> Q:
    return (p[0] - q[0], p[1] - q[1], p[2] - q[2])


def _cross(p: Q, q: Q) -> Q:
    return (p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0])


def _dot(p: Q, q: Q) -> Fraction:
    return p[0] * q[0] + p[1] * q[1] + p[2] * q[2]


def _turn(p: Sequence[Fraction], q: Sequence[Fraction], r: Sequence[Fraction]) -> int:
    d = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return (d > 0) - (d < 0)


def _on(p: Sequence[Fraction], q: Sequence[Fraction], r: Sequence[Fraction]) -> bool:
    return all(min(p[t], q[t]) <= r[t] <= max(p[t], q[t]) for t in (0, 1))


def _seg_seg(p: Any, q: Any, r: Any, s: Any) -> bool:
    d1, d2, d3, d4 = _turn(p, q, r), _turn(p, q, s), _turn(r, s, p), _turn(r, s, q)
    if d1 * d2 < 0 and d3 * d4 < 0:
        return True
    return ((d1 == 0 and _on(p, q, r)) or (d2 == 0 and _on(p, q, s))
            or (d3 == 0 and _on(r, s, p)) or (d4 == 0 and _on(r, s, q)))  # fmt: skip


def _inside(p: Any, t: Sequence[Any]) -> bool:
    o = _turn(t[0], t[1], t[2])
    return all(_turn(t[e], t[(e + 1) % 3], p) * o >= 0 for e in range(3))


def _seg_tri_2d(p: Any, q: Any, t: Sequence[Any]) -> bool:
    return (_inside(p, t) or _inside(q, t)
            or any(_seg_seg(p, q, t[e], t[(e + 1) % 3]) for e in range(3)))  # fmt: skip


def _interval(points: Sequence[Q], dist: Sequence[Fraction], d: Q) -> tuple[Fraction, Fraction]:
    """Where triangle (points, signed plane distances) meets the line of direction d."""
    ts = []
    for e in range(3):
        u, w = e, (e + 1) % 3
        pu, pw = _dot(d, points[u]), _dot(d, points[w])
        if dist[u] == 0:
            ts.append(pu)
        if dist[u] * dist[w] < 0:
            ts.append(pu + (pw - pu) * dist[u] / (dist[u] - dist[w]))
    return min(ts), max(ts)


def _exact(row: Any) -> Q:
    return (Fraction(float(row[0])), Fraction(float(row[1])), Fraction(float(row[2])))


def rational_pair(V: Any, F: Any, i: int, j: int) -> bool:  # noqa: N803
    """The improper-intersection rule decided by the Möller interval test in rationals."""
    fa, fb = [int(x) for x in F[i]], [int(x) for x in F[j]]
    p = [_exact(V[x]) for x in fa]
    q = [_exact(V[x]) for x in fb]
    n1 = _cross(_sub(p[1], p[0]), _sub(p[2], p[0]))
    n2 = _cross(_sub(q[1], q[0]), _sub(q[2], q[0]))
    if not any(n1) or not any(n2):
        return False  # degenerate: FN-KVL-02
    shared = len(set(fa) & set(fb))
    if shared == 3:
        return True
    dq = [_dot(n1, _sub(x, p[0])) for x in q]
    dp = [_dot(n2, _sub(x, q[0])) for x in p]
    if all(x > 0 for x in dq) or all(x < 0 for x in dq):
        return False
    if all(x > 0 for x in dp) or all(x < 0 for x in dp):
        return False
    if all(x == 0 for x in dq):  # coplanar: 2D on the projection keeping the most normal
        k = max(range(3), key=lambda t: abs(n1[t]))
        keep = [t for t in range(3) if t != k]
        p2 = [tuple(x[t] for t in keep) for x in p]
        q2 = [tuple(x[t] for t in keep) for x in q]
        if shared == 2:
            common = set(fa) & set(fb)
            u, v = [p2[fa.index(x)] for x in sorted(common)]
            oa = p2[next(x for x in range(3) if fa[x] not in common)]
            ob = q2[next(x for x in range(3) if fb[x] not in common)]
            return _turn(u, v, oa) * _turn(u, v, ob) > 0
        if shared == 1:
            (s,) = set(fa) & set(fb)
            ea = [p2[x] for x in range(3) if fa[x] != s]
            eb = [q2[x] for x in range(3) if fb[x] != s]
            return _seg_tri_2d(ea[0], ea[1], q2) or _seg_tri_2d(eb[0], eb[1], p2)
        return any(_seg_tri_2d(p2[e], p2[(e + 1) % 3], q2) for e in range(3)) or any(
            _seg_tri_2d(q2[e], q2[(e + 1) % 3], p2) for e in range(3)
        )
    if shared == 2:
        return False  # non-coplanar planes meet only along the shared edge
    d = _cross(n1, n2)
    lo1, hi1 = _interval(p, dp, d)
    lo2, hi2 = _interval(q, dq, d)
    lo, hi = max(lo1, lo2), min(hi1, hi2)
    return hi > lo if shared == 1 else hi >= lo  # shared vertex: more than that one point


# --- public API ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class SelfIntersectionReport:
    """FN-KVL-05 report; ``reason_code`` SELF_INTERSECTION_TIMEOUT means "not computed"."""

    pairs: NDArray[np.int32] | None  # (k, 2) intersecting pairs i < j, sorted
    candidate_pairs: int
    degenerate_faces: int
    reason_code: str | None = None
    samples: tuple[dict[str, Any], ...] = field(default=())

    @property
    def count(self) -> int | None:
        return None if self.pairs is None else int(self.pairs.shape[0])

    def as_json(self) -> dict[str, Any]:
        return {"self_intersecting_pairs": self.count, "samples": list(self.samples),
                "candidate_pairs": self.candidate_pairs,
                "degenerate_faces": self.degenerate_faces}  # fmt: skip


def _outside_domain(V: NDArray[np.float64]) -> NDArray[np.bool_]:  # noqa: N803
    a = np.abs(V)
    return np.any((a != 0) & ((a < DOMAIN_MIN) | (a > DOMAIN_MAX)), axis=1)


def _incremental_pairs(tree: Any, faces: NDArray[np.int64]) -> NDArray[np.int32]:
    found: set[tuple[int, int]] = set()
    for i in faces.tolist():
        for j in tree.faces_in_box(tree.face_lo[i], tree.face_hi[i]).tolist():
            if j != i:
                found.add((min(i, j), max(i, j)))
    if not found:
        return np.zeros((0, 2), np.int32)
    return np.array(sorted(found), dtype=np.int32)


def self_intersections(
    V: Any,  # noqa: N803 - DS-01
    F: Any,  # noqa: N803
    *,
    max_pairs: int,
    faces: Any = None,
) -> SelfIntersectionReport:
    """FN-KVL-05: the improperly intersecting triangle pairs of (V, F)."""
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
        raise KernelContractError("max_pairs: the configured work budget is required (no default)")
    # copies: build_bvh freezes the arrays it is given, and the caller's must stay writable
    tree = build_bvh(np.array(V, dtype=np.float64), np.array(F, dtype=np.int32))
    v, f = tree.V, tree.F
    if faces is None:
        pairs = tree.self_overlap_pairs()
    else:
        sub = np.asarray(faces)
        if sub.ndim != 1 or (sub.size and (sub.dtype.kind not in "iu" or sub.min() < 0
                                           or sub.max() >= f.shape[0])):  # fmt: skip
            raise KernelContractError("faces: 1-D face ids within 0..m-1 required")
        pairs = _incremental_pairs(tree, np.unique(sub.astype(np.int64)))
    axis = np.empty(f.shape[0], np.int8)
    if f.shape[0]:
        _axes(v, f, axis)
    degenerate = int(np.sum(axis < 0))
    if pairs.shape[0] > max_pairs:
        return SelfIntersectionReport(None, int(pairs.shape[0]), degenerate,
                                      SELF_INTERSECTION_TIMEOUT)  # fmt: skip
    out = np.zeros(pairs.shape[0], np.int8)
    if pairs.shape[0]:
        _narrow(v, f, axis, _outside_domain(v), pairs, out)
    for n in np.flatnonzero(out == UNDECIDED):
        i, j = int(pairs[n, 0]), int(pairs[n, 1])
        out[n] = YES if rational_pair(v, f, i, j) else NO
    hits = pairs[out == YES]
    samples = tuple(
        {"faces": [int(i), int(j)],
         "point": [float(x) for x in v[np.concatenate([f[i], f[j]])].mean(axis=0)]}
        for i, j in hits[:MAX_SAMPLES]
    )  # fmt: skip
    hits.setflags(write=False)
    return SelfIntersectionReport(hits, int(pairs.shape[0]), degenerate, None, samples)


def warm_up() -> None:
    """Compile (or load from cache) the narrow-phase kernels (X-06 §6.4)."""
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0.2, 0.2, -1], [0.2, 0.2, 1], [0, 0, 1]])
    f = np.array([[0, 1, 2], [3, 4, 5], [0, 1, 5], [0, 2, 5]], np.int32)
    self_intersections(v, f, max_pairs=100)
    self_intersections(v, f, max_pairs=100, faces=[1])
