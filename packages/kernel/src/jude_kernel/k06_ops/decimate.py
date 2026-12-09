"""FN-KOP-03 Decimate as recorded operation (ALG-17, ALG-41; FR-022, NFR-03; IDR-25).

Reduces the face count of a mesh to ``target_faces`` by quadric-error edge collapse
(Garland-Heckbert) with topology constraints, deterministically, and reports how far the result
moved from the input. It is a cleanup op (it changes topology: anchors made before it are
invalidated, FN-KAN-02) that the domain enables only when a scan exceeds N (IDR-25).

1. **Quadrics.** Each vertex accumulates Q = Σ p pᵀ over the planes of its faces (unit normal,
   unit weight). Every boundary edge adds the plane through the edge perpendicular to its face
   (boundary quadrics, ALG-17), so moving the boundary costs error and a straight boundary does
   not.
2. **Candidates.** For an edge (a, b) with a < b the placement is the best of a, b and their
   midpoint (subset placement, the FS's fallback, chosen as the rule: no near-singular 3x3
   solve, hence no tolerance), by cost vᵀ(Q_a + Q_b)v; ties keep the earlier of (a, b, mid).
   Boundary rules: a boundary edge collapses to any of the three; an interior edge with one
   boundary end collapses onto that end; an interior edge between two boundary vertices never
   collapses (it would pinch the surface). Which vertices are on the boundary is decided once:
   a collapse that passes step 4 keeps every boundary loop, so the set never changes.
3. **Order.** A priority queue by (cost, smaller vertex id, larger vertex id) (ALG-17's
   deterministic tie-break). Stale entries are skipped by per-vertex stamps; after a collapse
   the edges of the kept vertex are queued again with their new costs. An edge refused by a
   step-4 check is dropped until one of its ends changes (Garland-Heckbert's scheme); if that
   leaves the target unreached, the warning says so.
4. **Constraints, checked when an edge is taken.** No end is locked (a non-manifold edge or
   fan, or a face with a repeated index: the op leaves non-manifold places alone, "manifold in
   the region of collapses"); the link condition (the common neighbours of a and b are exactly
   the edge's opposite vertices, and for an interior edge those two are not joined); at least
   one face survives around the edge; no surviving face flips by more than 90 degrees or
   becomes degenerate, decided by exact ``orient3d_nb`` (n_new · n_old > 0).
5. **Stop** when the face count reaches ``target_faces`` or no valid collapse remains. A result
   more than 1 % above the target is still returned, with the warning TARGET_NOT_REACHED.
6. **Compact**: surviving vertices in ascending input order, surviving faces in ascending input
   order with their face tags; vertex attributes follow their vertex.
7. **Report**: faces before and after, the target, the one-sided vertex-sampled Hausdorff from
   the output vertices to the input surface (FN-KCP-04: max_displacement_mm and rms), the
   Euler characteristic before and after and the manifold check (FN-KVL-01); a result that is
   less manifold than its input fails with VALIDITY_FAILED (never expected).
"""

from dataclasses import dataclass
import math
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import Frame, MeshArrays
from jude_kernel.k02_validate.topology import edge_topology, non_manifold_vertex_mask
from jude_kernel.k07_compare.deviation import one_sided_hausdorff
from jude_kernel.shared.bvh import build_bvh
from jude_kernel.shared.jit import kernel_jit
from jude_kernel.shared.predicates import orient3d_nb

TARGET_NOT_REACHED: Final = "TARGET_NOT_REACHED"
VALIDITY_FAILED: Final = "VALIDITY_FAILED"
TOLERANCE_PCT: Final = 1  # FS: "stop at target_faces (±1 %)"
NONE: Final = -1


@dataclass(frozen=True)
class Decimation:
    mesh: MeshArrays | None
    report: dict[str, Any]
    reason_code: str | None = None


@kernel_jit
def _add_plane(Q: Any, v: int, nx: float, ny: float, nz: float, d: float) -> None:  # noqa: N803
    Q[v, 0] += nx * nx
    Q[v, 1] += nx * ny
    Q[v, 2] += nx * nz
    Q[v, 3] += nx * d
    Q[v, 4] += ny * ny
    Q[v, 5] += ny * nz
    Q[v, 6] += ny * d
    Q[v, 7] += nz * nz
    Q[v, 8] += nz * d
    Q[v, 9] += d * d


@kernel_jit
def _unit(x: float, y: float, z: float) -> tuple[float, float, float, bool]:
    s = math.sqrt(x * x + y * y + z * z)
    if s == 0.0:
        return 0.0, 0.0, 0.0, False
    return x / s, y / s, z / s, True


@kernel_jit
def _quadrics(V: Any, F: Any, boundary_edges: Any, edge_face: Any, Q: Any) -> None:  # noqa: N803
    for f in range(F.shape[0]):
        a, b, c = F[f, 0], F[f, 1], F[f, 2]
        ux, uy, uz = V[b, 0] - V[a, 0], V[b, 1] - V[a, 1], V[b, 2] - V[a, 2]
        wx, wy, wz = V[c, 0] - V[a, 0], V[c, 1] - V[a, 1], V[c, 2] - V[a, 2]
        nx, ny, nz, ok = _unit(uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx)
        if not ok:
            continue
        d = -(nx * V[a, 0] + ny * V[a, 1] + nz * V[a, 2])
        for v in (a, b, c):
            _add_plane(Q, v, nx, ny, nz, d)
    for k in range(boundary_edges.shape[0]):
        u, w, f = boundary_edges[k, 0], boundary_edges[k, 1], edge_face[k]
        a, b, c = F[f, 0], F[f, 1], F[f, 2]
        ux, uy, uz = V[b, 0] - V[a, 0], V[b, 1] - V[a, 1], V[b, 2] - V[a, 2]
        wx, wy, wz = V[c, 0] - V[a, 0], V[c, 1] - V[a, 1], V[c, 2] - V[a, 2]
        fx, fy, fz = uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx
        ex, ey, ez = V[w, 0] - V[u, 0], V[w, 1] - V[u, 1], V[w, 2] - V[u, 2]
        nx, ny, nz, ok = _unit(ey * fz - ez * fy, ez * fx - ex * fz, ex * fy - ey * fx)
        if not ok:
            continue
        d = -(nx * V[u, 0] + ny * V[u, 1] + nz * V[u, 2])
        _add_plane(Q, u, nx, ny, nz, d)
        _add_plane(Q, w, nx, ny, nz, d)


@kernel_jit
def _cost(Q: Any, a: int, b: int, x: float, y: float, z: float) -> float:  # noqa: N803
    q = Q[a] + Q[b]
    return float(q[0] * x * x + 2.0 * q[1] * x * y + 2.0 * q[2] * x * z + 2.0 * q[3] * x
            + q[4] * y * y + 2.0 * q[5] * y * z + 2.0 * q[6] * y
            + q[7] * z * z + 2.0 * q[8] * z + q[9])  # fmt: skip


@kernel_jit
def _position(V: Any, a: int, b: int, choice: int) -> tuple[float, float, float]:  # noqa: N803
    if choice == 0:
        return V[a, 0], V[a, 1], V[a, 2]
    if choice == 1:
        return V[b, 0], V[b, 1], V[b, 2]
    return (V[a, 0] + V[b, 0]) * 0.5, (V[a, 1] + V[b, 1]) * 0.5, (V[a, 2] + V[b, 2]) * 0.5


@kernel_jit
def _faces_of(v: int, head: Any, nxt: Any, F: Any, falive: Any, out: Any) -> int:  # noqa: N803
    """The live faces of v into out (grown by the caller); returns the count or -needed."""
    k = 0
    s = head[v]
    while s != NONE:
        f = s // 3
        if falive[f] and F[f, s % 3] == v:
            if k < out.shape[0]:
                out[k] = f
            k += 1
        s = nxt[s]
    return k if k <= out.shape[0] else -k


@kernel_jit
def _ring(v: int, head: Any, nxt: Any, F: Any, falive: Any) -> tuple[Any, Any]:  # noqa: N803
    """(faces, neighbours) of v, each ascending and unique."""
    buf = np.empty(16, np.int64)
    k = _faces_of(v, head, nxt, F, falive, buf)
    if k < 0:
        buf = np.empty(-k, np.int64)
        k = _faces_of(v, head, nxt, F, falive, buf)
    faces = np.sort(buf[:k])
    nb = np.empty(2 * k, np.int64)
    for i in range(k):
        f = faces[i]
        j = 0
        for c in range(3):
            if F[f, c] != v:
                nb[2 * i + j] = F[f, c]
                j += 1
    return faces, np.unique(nb)


@kernel_jit
def _shared(a: int, b: int, fa: Any, F: Any) -> tuple[int, int, int, int, int]:  # noqa: N803
    """Faces of a that hold b: (count, face0, opp0, face1, opp1)."""
    cnt, f0, o0, f1, o1 = 0, NONE, NONE, NONE, NONE
    for f in fa:
        if F[f, 0] == b or F[f, 1] == b or F[f, 2] == b:
            opp = F[f, 0] + F[f, 1] + F[f, 2] - a - b
            if cnt == 0:
                f0, o0 = f, opp
            elif cnt == 1:
                f1, o1 = f, opp
            cnt += 1
    return cnt, f0, o0, f1, o1


@kernel_jit
def _plan(a: int, b: int, V: Any, Q: Any, F: Any, head: Any, nxt: Any, falive: Any,  # noqa: N803
          valive: Any, lock: Any, bnd: Any) -> tuple[bool, float, int]:  # fmt: skip
    """Step 2: (allowed, cost, choice) for the edge a < b."""
    if not (valive[a] and valive[b]) or lock[a] or lock[b]:
        return False, 0.0, 0
    fa, _ = _ring(a, head, nxt, F, falive)
    cnt, _, _, _, _ = _shared(a, b, fa, F)
    if cnt != 1 and cnt != 2:
        return False, 0.0, 0
    lo_choice, hi_choice = 0, 2
    if cnt == 2:
        ba, bb = bnd[a], bnd[b]
        if ba and bb:
            return False, 0.0, 0
        if ba:
            hi_choice = 0
        elif bb:
            lo_choice = 1
            hi_choice = 1
    best, best_cost = NONE, 0.0
    for choice in range(lo_choice, hi_choice + 1):
        x, y, z = _position(V, a, b, choice)
        c = _cost(Q, a, b, x, y, z)
        if best == NONE or c < best_cost:
            best, best_cost = choice, c
    return True, best_cost, best


@kernel_jit
def _valid(a: int, b: int, x: float, y: float, z: float, V: Any, F: Any, head: Any,  # noqa: N803
           nxt: Any, falive: Any) -> bool:  # fmt: skip
    """Step 4 (locks were checked by the plan): link condition, survivors, no flip."""
    fa, na = _ring(a, head, nxt, F, falive)
    fb, nb = _ring(b, head, nxt, F, falive)
    cnt, f0, o0, f1, o1 = _shared(a, b, fa, F)
    if cnt != 1 and cnt != 2:
        return False
    for u in na:  # every common neighbour must be an opposite vertex of the edge
        if u != b:
            for w in nb:
                if w == u and u != o0 and u != o1:
                    return False
    if cnt == 2:
        _, no = _ring(o0, head, nxt, F, falive)
        for w in no:
            if w == o1:
                return False
    survivors = 0
    for side in range(2):
        faces = fa if side == 0 else fb
        for f in faces:
            if f == f0 or f == f1:
                continue
            survivors += 1
            p = np.empty((3, 3))
            for c in range(3):
                v = F[f, c]
                if v == a or v == b:
                    p[c, 0], p[c, 1], p[c, 2] = x, y, z
                else:
                    p[c, 0], p[c, 1], p[c, 2] = V[v, 0], V[v, 1], V[v, 2]
            i0, i1, i2 = F[f, 0], F[f, 1], F[f, 2]
            ux, uy, uz = V[i1, 0] - V[i0, 0], V[i1, 1] - V[i0, 1], V[i1, 2] - V[i0, 2]
            wx, wy, wz = V[i2, 0] - V[i0, 0], V[i2, 1] - V[i0, 1], V[i2, 2] - V[i0, 2]
            nx, ny, nz = uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx
            o = orient3d_nb(p[0, 0], p[0, 1], p[0, 2], p[1, 0], p[1, 1], p[1, 2],
                            p[2, 0], p[2, 1], p[2, 2],
                            p[0, 0] + nx, p[0, 1] + ny, p[0, 2] + nz)  # fmt: skip
            if o != 1:
                return False
    return survivors > 0


@kernel_jit
def _incidence(F: Any, n: int) -> tuple[Any, Any, Any]:  # noqa: N803
    """Per vertex, a linked list of its face corners (slot 3 f + k) in input order."""
    m = F.shape[0]
    head = np.full(n, NONE, np.int64)
    tail = np.full(n, NONE, np.int64)
    nxt = np.full(3 * m, NONE, np.int64)
    for s in range(3 * m):
        v = F[s // 3, s % 3]
        if head[v] == NONE:
            head[v] = s
        else:
            nxt[tail[v]] = s
        tail[v] = s
    return head, tail, nxt


@kernel_jit
def _less(hc: Any, hi: Any, i: int, j: int) -> bool:
    """Queue order: (cost, smaller vertex id, larger vertex id)."""
    if hc[i] != hc[j]:
        return bool(hc[i] < hc[j])
    if hi[i, 0] != hi[j, 0]:
        return bool(hi[i, 0] < hi[j, 0])
    return bool(hi[i, 1] < hi[j, 1])


@kernel_jit
def _swap(hc: Any, hi: Any, i: int, j: int) -> None:
    hc[i], hc[j] = hc[j], hc[i]
    for k in range(5):
        hi[i, k], hi[j, k] = hi[j, k], hi[i, k]


@kernel_jit
def _push(hc: Any, hi: Any, size: int, cost: float, a: int, b: int, sa: int, sb: int,
          choice: int) -> tuple[Any, Any, int]:  # fmt: skip
    """Push one entry (row of hi: a, b, stamp a, stamp b, choice); grows the arrays."""
    if size == hc.shape[0]:
        hc2 = np.empty(2 * hc.shape[0], np.float64)
        hi2 = np.empty((2 * hc.shape[0], 5), np.int64)
        hc2[:size] = hc[:size]
        hi2[:size] = hi[:size]
        hc, hi = hc2, hi2
    hc[size] = cost
    hi[size, 0], hi[size, 1], hi[size, 2], hi[size, 3], hi[size, 4] = a, b, sa, sb, choice
    i = size
    while i > 0 and _less(hc, hi, i, (i - 1) // 2):
        _swap(hc, hi, i, (i - 1) // 2)
        i = (i - 1) // 2
    return hc, hi, size + 1


@kernel_jit
def _pop(hc: Any, hi: Any, size: int) -> int:
    """Move the smallest entry to index ``size - 1``; returns the new size."""
    size -= 1
    _swap(hc, hi, 0, size)
    i = 0
    while True:
        left, right, best = 2 * i + 1, 2 * i + 2, i
        if left < size and _less(hc, hi, left, best):
            best = left
        if right < size and _less(hc, hi, right, best):
            best = right
        if best == i:
            return size
        _swap(hc, hi, i, best)
        i = best


@kernel_jit
def _decimate(V: Any, F: Any, Q: Any, lock: Any, bnd: Any, edges: Any,  # noqa: N803
              target: int) -> tuple[Any, Any, int]:  # fmt: skip
    """Steps 3-5 in place on V, F, Q; returns (falive, valive, live faces)."""
    n, m = V.shape[0], F.shape[0]
    head, tail, nxt = _incidence(F, n)
    falive = np.ones(m, np.bool_)
    valive = np.ones(n, np.bool_)
    stamp = np.zeros(n, np.int64)
    hc = np.empty(max(16, edges.shape[0]), np.float64)
    hi = np.empty((max(16, edges.shape[0]), 5), np.int64)
    size = 0
    for k in range(edges.shape[0]):
        a, b = edges[k, 0], edges[k, 1]
        ok, cost, choice = _plan(a, b, V, Q, F, head, nxt, falive, valive, lock, bnd)
        if ok:
            hc, hi, size = _push(hc, hi, size, cost, a, b, 0, 0, choice)
    live = m
    while size > 0 and live > target:
        size = _pop(hc, hi, size)
        a, b, sa, sb, choice = hi[size, 0], hi[size, 1], hi[size, 2], hi[size, 3], hi[size, 4]
        if not (valive[a] and valive[b]) or stamp[a] != sa or stamp[b] != sb:
            continue  # stale: an end has changed since the entry was queued
        x, y, z = _position(V, a, b, choice)
        if not _valid(a, b, x, y, z, V, F, head, nxt, falive):
            continue
        fa, _ = _ring(a, head, nxt, F, falive)
        cnt, f0, _, f1, _ = _shared(a, b, fa, F)
        falive[f0] = False
        if cnt == 2:
            falive[f1] = False
        live -= cnt
        s = head[b]
        while s != NONE:  # b's corners now belong to a
            if F[s // 3, s % 3] == b:
                F[s // 3, s % 3] = a
            s = nxt[s]
        nxt[tail[a]] = head[b]
        tail[a] = tail[b]
        valive[b] = False
        V[a, 0], V[a, 1], V[a, 2] = x, y, z
        for j in range(10):
            Q[a, j] += Q[b, j]
        stamp[a] += 1
        _, na = _ring(a, head, nxt, F, falive)
        for u in na:  # a's edges have new costs
            lo, hi_ = min(a, u), max(a, u)
            ok, cost, choice = _plan(lo, hi_, V, Q, F, head, nxt, falive, valive, lock, bnd)
            if ok:
                hc, hi, size = _push(hc, hi, size, cost, lo, hi_, stamp[lo], stamp[hi_], choice)
    return falive, valive, live


def _boundary(
    faces: NDArray[np.int64],
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]:
    """(unique edges (lo, hi) ascending, boundary edges as (u, w), the face of each)."""
    m = faces.shape[0]
    a = faces.reshape(-1)
    b = np.roll(faces, -1, axis=1).reshape(-1)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    pairs = np.stack([lo, hi], axis=1)
    uniq, inverse, counts = np.unique(pairs, axis=0, return_inverse=True, return_counts=True)
    single = counts[inverse.reshape(-1)] == 1
    face = np.repeat(np.arange(m, dtype=np.int64), 3)
    return (uniq.astype(np.int64), np.stack([a[single], b[single]], axis=1).astype(np.int64),
            face[single])  # fmt: skip


def decimate(mesh: MeshArrays, *, target_faces: int) -> Decimation:
    """FN-KOP-03 on ``mesh``: the decimated mesh and the report."""
    if isinstance(target_faces, bool) or not isinstance(target_faces, int) or target_faces < 1:
        raise KernelContractError("target_faces: a positive integer is required (no default)")
    V = np.array(mesh.V, dtype=np.float64)  # noqa: N806 - DS-01
    F = np.array(mesh.F, dtype=np.int64)  # noqa: N806
    m = F.shape[0]
    before = edge_topology(V, F)
    report: dict[str, Any] = {"faces_before": m, "target_faces": target_faces,
                              "euler_before": before.euler_characteristic}  # fmt: skip
    if m <= target_faces:
        return Decimation(mesh, {**report, "faces": m, "decimated": False, "warnings": [],
                                 "max_displacement_mm": 0.0, "rms_displacement_mm": 0.0,
                                 "euler_after": before.euler_characteristic,
                                 "non_manifold_edges": before.non_manifold_edges,
                                 "non_manifold_vertices":
                                     before.non_manifold_vertices})  # fmt: skip
    edges, boundary_edges, edge_face = _boundary(F)
    Q = np.zeros((V.shape[0], 10))  # noqa: N806
    _quadrics(V, F, boundary_edges, edge_face, Q)
    lock = non_manifold_vertex_mask(V.shape[0], F)
    bnd = np.zeros(V.shape[0], np.bool_)  # constant: a valid collapse keeps every boundary loop
    bnd[boundary_edges.reshape(-1)] = True
    falive, _, live = _decimate(V, F, Q, lock, bnd, edges, target_faces)
    faces = np.flatnonzero(falive)
    used = np.unique(F[faces].reshape(-1))
    new_id = np.full(V.shape[0], -1, np.int64)
    new_id[used] = np.arange(used.shape[0])
    out_f = new_id[F[faces]]
    tags = None if mesh.face_tags is None else np.asarray(mesh.face_tags)[faces]
    attrs = {k: np.asarray(v)[used] for k, v in mesh.vertex_attrs.items()}
    out = MeshArrays.create(V[used], out_f, frame=mesh.frame, face_tags=tags, vertex_attrs=attrs)
    after = edge_topology(out.V, out.F)
    dev = one_sided_hausdorff(out.V, build_bvh(np.array(mesh.V), np.array(mesh.F)))
    limit = target_faces + (target_faces * TOLERANCE_PCT) // 100
    report |= {"faces": int(live), "decimated": True,
               "warnings": [TARGET_NOT_REACHED] if live > limit else [],
               "max_displacement_mm": dev.max, "rms_displacement_mm": dev.rms,
               "euler_after": after.euler_characteristic,
               "non_manifold_edges": after.non_manifold_edges,
               "non_manifold_vertices": after.non_manifold_vertices}  # fmt: skip
    if (after.non_manifold_edges > before.non_manifold_edges
            or after.non_manifold_vertices > before.non_manifold_vertices):  # fmt: skip
        return Decimation(None, report, VALIDITY_FAILED)
    return Decimation(out, report)


def warm_up() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0.5, 0.5, 0]])
    f = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    decimate(MeshArrays.create(v, f, frame=Frame.F_SCAN), target_faces=2)
