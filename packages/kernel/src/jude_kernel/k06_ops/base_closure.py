"""FN-KOP-06 Positive closure and base, ``positive.close_base`` (ALG-24, ALG-23, ALG-25, ALG-10,
ALG-13; FR-173, FR-080, VER-15, STK-04; IDR-01, IDR-30).

Turns the open head surface (F_anat) into a closed solid positive with a flat base (option A):
cut at the base plane Π, extrude the cut contour by ``extension_mm`` along the base normal, cap
it with a planar triangulation, check the result as a solid. By IDR-01 the domain records this
op as the pinned last op of every design; the kernel only computes it.

**Parameters** (all required, none defaulted: the base is a clinic value, DEC-029):
- ``base_point`` p and ``base_normal`` n: Π = {x : n̂·(x - p) = 0}, with n̂ = n / ‖n‖ pointing
  away from the head (towards the base side, which is discarded);
- ``extension_mm`` e ≥ 0: the height of the prism wall below the cut;
- ``max_pairs``: the self-intersection work budget of the final check (FN-KVL-05/07).

**Steps** (FN-KOP-06.1 … 06.5):

1. **Cut** (ALG-23, the FN-KMS-01 tie rule). d_i = n̂·(v_i - p) in fixed-order arithmetic. A
   vertex with d < 0 is on the head side and is **copied bitwise**; d ≥ 0 (d = 0 included) is
   the base side and is discarded. A crossed edge gives one cut point,
   x = v_a + t (v_b - v_a), t = d_a / (d_a - d_b) with a < b, computed once per edge, exactly
   as FN-KMS-01 does. Faces wholly on the head side are kept; crossed faces are clipped to
   their head-side polygon (a triangle or a quad split from its first corner).

   *Coincident cut points.* A vertex with d = 0 is the cut point of every crossed edge that
   ends at it (t gives the vertex itself), so all those edges share that one cut vertex, copied
   bitwise. More generally, cut points whose coordinates are bit-identical are one vertex
   (the first by key): a plane that passes within rounding of a vertex makes its edges' points
   round to the same double. FN-KMS-01 keeps such coincident points separately for measurement
   (T14); for a solid they must be one vertex, or the contour would have zero-length steps and
   the base would be torn. No coordinate changes. A clipped face whose corners merge is
   triangulated over its distinct corners (fewer triangles, never a zero-length edge).

   *Known limit.* A plane that passes within float rounding of vertices without touching them
   exactly (|d| of order 1e-15 mm or less, d ≠ 0) gives cut points that differ by an ulp from
   edge to edge. They are distinct points, so the exact simplicity test sees a zig-zag and
   rejects the contour (OP_REJECTED_NON_SIMPLE_CONTOUR): a safe refusal, never a torn base.
   Snapping them together would need a tolerance, which DEC-025 does not allow. A plane on the
   vertices (d = 0) or any visible distance away closes normally. Likewise, an
   ``extension_mm`` below the float resolution of the contour coordinates (e.g. 1e-24 mm) puts
   the wall's top ring on the contour: the wall has zero area and FN-KVL-07 refuses the result
   (VALIDITY_FAILED).
2. **Contour checks** (FN-KOP-06.2). Of the kept part's boundary loops, exactly one may exist
   and it must consist of cut vertices (the cut contour C):
   - any other boundary loop (a hole above Π, an open rim) -> OP_REJECTED_OPEN_BOUNDARY, with
     the loops listed;
   - several loops on Π -> OP_REJECTED_MULTIPLE_CONTOURS;
   - none: nothing was kept, or the plane misses a closed surface -> OP_REJECTED_NO_CONTOUR;
   - C must be a simple polygon in the plane coordinates (orthonormal ê₁, ê₂ with
     ê₁ x ê₂ = n̂): no two segments meet except neighbours at their shared end, tested with
     exact orient2d on the projected doubles (ALG-25) -> else OP_REJECTED_NON_SIMPLE_CONTOUR.
3. **Prism wall** (FN-KOP-06.3), when e > 0: C' = C + e·n̂; each step C_i -> C_{i+1} gives the
   quad (C_i, C_{i+1}, C'_{i+1}, C'_i) as two triangles.
4. **Planar cap** (FN-KOP-06.4): C' (or C when e = 0) is triangulated by ear clipping without
   Steiner points (ALG-25): k - 2 triangles, exact orient2d, a strictly convex ear whose closed
   triangle holds no other contour vertex, the smallest-index ear first. C' projects to the
   same plane coordinates as C, so both use C's.
5. **Orientation and validation** (FN-KOP-06.5, ALG-10, IDR-30). Wall and cap faces are wound
   by construction to match the kept surface across every contour edge. If the closed result
   has negative volume (an inward scan), every face is flipped and the report says so. The
   result must pass FN-KVL-07 (``validate.solid``); otherwise the op is rejected with
   VALIDITY_FAILED and the validity report (SAF-09: no partial geometry).

**Output.** One mesh in F_anat with face tags: SCAN (kept whole faces, or their input tags),
CUT (clipped faces), WALL, CAP. Vertices: the kept head-side vertices in input order (bitwise),
then the cut vertices (sorted by edge or vertex key), then the wall's top vertices in contour
order. Everything is deterministic.

Numbers: no tolerance is used. The cut points lie on Π within float64 rounding of the
formula above; the tests check |n̂·(x - p)| ≤ e = 0.011 mm (DEC-025) with a wide margin.
"""

from dataclasses import dataclass, field
import math
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import FaceTag, Frame, MeshArrays
from jude_kernel.k02_validate.closure import closure_metrics
from jude_kernel.k02_validate.solid import validate_solid
from jude_kernel.k02_validate.topology import edge_topology
from jude_kernel.shared.exact_order import dot3
from jude_kernel.shared.jit import kernel_jit
from jude_kernel.shared.predicates import OUT_OF_DOMAIN, orient2d_nb

OPEN_BOUNDARY: Final = "OP_REJECTED_OPEN_BOUNDARY"
MULTIPLE_CONTOURS: Final = "OP_REJECTED_MULTIPLE_CONTOURS"
NON_SIMPLE_CONTOUR: Final = "OP_REJECTED_NON_SIMPLE_CONTOUR"
NO_CONTOUR: Final = "OP_REJECTED_NO_CONTOUR"
EMPTY: Final = "OP_REJECTED_EMPTY"
VALIDITY_FAILED: Final = "VALIDITY_FAILED"

SIMPLE: Final = 0
NOT_SIMPLE: Final = 1
DOMAIN: Final = 2  # a plane coordinate outside the predicates' exact domain


@dataclass(frozen=True)
class Closure:
    """FN-KOP-06 result: the closed mesh, or a rejection reason code with its report."""

    mesh: MeshArrays | None
    reason_code: str | None
    report: dict[str, Any] = field(default_factory=dict)


# --- helpers ---------------------------------------------------------------------------------


def _vec3(value: Any, name: str) -> NDArray[np.float64]:
    a = np.asarray(value, dtype=np.float64).reshape(-1)
    if a.shape != (3,) or not np.all(np.isfinite(a)):
        raise KernelContractError(f"{name}: three finite numbers required")
    return a


def _unit(n: NDArray[np.float64]) -> NDArray[np.float64]:
    norm = math.sqrt(math.fsum(float(x) * float(x) for x in n))
    if norm == 0.0 or not math.isfinite(norm):
        raise KernelContractError("base_normal: a non-zero finite vector required")
    out: NDArray[np.float64] = n / norm
    return out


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
        raise KernelContractError("cap: a plane coordinate is outside the exact domain")
    order = np.arange(k) if turn > 0 else np.arange(k)[::-1].copy()
    tris = np.empty((k - 2, 3), np.int64)
    status = _ear_clip(np.ascontiguousarray(x[order]), np.ascontiguousarray(y[order]), tris)
    if status == 2:
        raise KernelContractError("cap: a plane coordinate is outside the exact domain")
    if status == 1:  # pragma: no cover - two-ears theorem: a simple polygon always has an ear
        raise KernelContractError("cap: no ear found in a simple polygon")
    tris = order[tris]
    return tris if turn > 0 else tris[:, ::-1].copy()


# --- the operation ---------------------------------------------------------------------------


def _cut(
    v: NDArray[np.float64], f: NDArray[np.int64], d: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.int64], NDArray[np.int64], NDArray[np.int64], int]:
    """(V, F, source face, is-clipped flag, number of kept vertices) of the head-side part."""
    neg = d < 0
    nneg = neg[f].sum(axis=1)
    whole = np.flatnonzero(nneg == 3)
    clipped = np.flatnonzero((nneg == 1) | (nneg == 2))
    used = np.zeros(v.shape[0], bool)
    used[f[nneg > 0].reshape(-1)] = True
    kept = np.flatnonzero(used & neg)
    new_id = np.full(v.shape[0], -1, np.int64)
    new_id[kept] = np.arange(kept.size)

    polys: list[list[tuple[int, int, int]]] = []
    for row in f[clipped].tolist():
        poly: list[tuple[int, int, int]] = []
        for i in range(3):
            a, b = row[i], row[(i + 1) % 3]
            if neg[a]:
                poly.append((0, a, -1))
            if neg[a] != neg[b]:
                w = b if neg[a] else a  # the base-side end
                if d[w] == 0.0:
                    poly.append((1, w, -1))  # on the plane: the vertex itself
                else:
                    poly.append((2, min(a, b), max(a, b)))
        polys.append(poly)
    keys = sorted({p for poly in polys for p in poly if p[0] != 0})
    raw = np.empty((len(keys), 3), np.float64)
    for i, (kind, a, b) in enumerate(keys):
        if kind == 1:
            raw[i] = v[a]
        else:  # FN-KMS-01.2: once per edge, a < b
            t = d[a] / (d[a] - d[b])
            raw[i] = v[a] + t * (v[b] - v[a])
    # bit-identical cut points are one vertex (the first key wins): no zero-length contour steps
    first: dict[bytes, int] = {}
    rows: list[int] = []
    cut_id: dict[tuple[int, int, int], int] = {}
    for i, key in enumerate(keys):
        bits = raw[i].tobytes()
        if bits not in first:
            first[bits] = len(rows)
            rows.append(i)
        cut_id[key] = kept.size + first[bits]
    pts = raw[np.array(rows, np.int64)] if rows else raw

    def vid(p: tuple[int, int, int]) -> int:
        return int(new_id[p[1]]) if p[0] == 0 else cut_id[p]

    faces = [new_id[f[whole]]]
    source = [whole]
    for face, poly in zip(clipped.tolist(), polys, strict=True):
        ids = [vid(p) for p in poly]
        ids = [x for i, x in enumerate(ids) if x != ids[i - 1]]  # merged corners
        tri = [[ids[0], ids[i], ids[i + 1]] for i in range(1, len(ids) - 1)]
        if tri:
            faces.append(np.array(tri, np.int64))
            source.append(np.full(len(tri), face, np.int64))
    out_f = np.concatenate(faces) if faces else np.zeros((0, 3), np.int64)
    src = np.concatenate(source)
    flag = np.zeros(src.size, np.int64)
    flag[whole.size :] = 1
    return np.concatenate([v[kept], pts]), out_f, src, flag, int(kept.size)


def _loops_report(loops: Any, n_kept: int) -> list[dict[str, Any]]:
    return [{"id": lp.id, "vertices": len(lp.vertices), "closed": lp.closed,
             "on_plane": lp.closed and all(i >= n_kept for i in lp.vertices),
             "perimeter_mm": lp.perimeter_mm, "centroid": list(lp.centroid)}
            for lp in loops]  # fmt: skip


def close_base(
    mesh: MeshArrays, *, base_point: Any, base_normal: Any, extension_mm: Any, max_pairs: int
) -> Closure:
    """FN-KOP-06: the closed positive with its base, or the reason it cannot be made."""
    if mesh.display_only:
        raise KernelContractError("a display_only mesh is never kernel input (INV-10)")
    if mesh.frame is not Frame.F_ANAT:
        raise KernelContractError(f"positive.close_base takes the F_anat surface, got {mesh.frame}")
    p = _vec3(base_point, "base_point")
    n = _unit(_vec3(base_normal, "base_normal"))
    if isinstance(extension_mm, bool) or not isinstance(extension_mm, (int, float)):
        raise KernelContractError("extension_mm: a number >= 0 required")
    e = float(extension_mm)
    if not math.isfinite(e) or e < 0.0:
        raise KernelContractError("extension_mm: a finite number >= 0 required")
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
        raise KernelContractError("max_pairs: the configured work budget is required (no default)")
    if mesh.n_faces == 0:
        return Closure(None, EMPTY, {"faces": 0})

    v, f = mesh.V, mesh.F.astype(np.int64)
    d = dot3(v - p, n)  # fixed order, no BLAS (TD-19); the FN-KMS-01 distances
    kv, kf, src, clipped, n_kept = _cut(v, f, d)
    if kf.shape[0] == 0:
        return Closure(None, NO_CONTOUR, {"kept_faces": 0})

    # 2. contour checks
    topo = edge_topology(kv, kf)
    loops = _loops_report(topo.loops, n_kept)
    on_plane = [lp for lp, r in zip(topo.loops, loops, strict=True) if r["on_plane"]]
    if len(on_plane) != len(loops):
        return Closure(None, OPEN_BOUNDARY, {"loops": loops})
    if not on_plane:
        return Closure(None, NO_CONTOUR, {"loops": loops})
    if len(on_plane) > 1:
        return Closure(None, MULTIPLE_CONTOURS, {"loops": loops})
    # FN-KVL-01 traces a loop along the faces' own half-edges: C_i -> C_{i+1} is the direction in
    # which the kept faces traverse it, so the wall and cap below wind the opposite way.
    c = np.array(on_plane[0].vertices, np.int64)
    e1, e2 = plane_basis(n)
    rel = kv[c] - p
    px, py = dot3(rel, e1), dot3(rel, e2)
    simple = _simple_polygon(np.ascontiguousarray(px), np.ascontiguousarray(py))
    if simple == DOMAIN:
        raise KernelContractError("contour: a plane coordinate is outside the exact domain")
    if simple == NOT_SIMPLE:
        return Closure(None, NON_SIMPLE_CONTOUR, {"loops": loops})

    # 3. wall, 4. cap
    k = c.size
    nxt = np.roll(np.arange(k), -1)
    if e > 0.0:
        top = kv.shape[0] + np.arange(k)
        all_v = np.concatenate([kv, kv[c] + e * n])
        wall = np.concatenate([np.stack([c[nxt], c, top], axis=1),
                               np.stack([c[nxt], top, top[nxt]], axis=1)])  # fmt: skip
        ring = top
    else:
        all_v, wall, ring = kv, np.zeros((0, 3), np.int64), c
    rev = np.arange(k)[::-1]  # the cap traverses the ring backwards (C'_{i+1} -> C'_i)
    cap = ring[rev][triangulate_polygon(px[rev], py[rev])]

    in_tags = mesh.face_tags
    scan_tags = (np.full(int(np.sum(clipped == 0)), int(FaceTag.SCAN), np.int64) if in_tags is None
                 else in_tags[src[clipped == 0]].astype(np.int64))  # fmt: skip
    tags = np.concatenate([scan_tags, np.full(int(np.sum(clipped == 1)), int(FaceTag.CUT)),
                           np.full(wall.shape[0], int(FaceTag.WALL)),
                           np.full(cap.shape[0], int(FaceTag.CAP))]).astype(np.int64)  # fmt: skip
    all_f = np.concatenate([kf, wall, cap])

    # 5. orientation and validation
    volume = closure_metrics(all_v, all_f).volume_mm3
    flipped = volume is not None and volume < 0.0
    if flipped:
        all_f = all_f[:, ::-1].copy()
    validity = validate_solid(all_v, all_f, max_pairs=max_pairs)
    counts = {name: int(np.sum(tags == int(tag))) for name, tag in
              (("scan", FaceTag.SCAN), ("cut", FaceTag.CUT), ("wall", FaceTag.WALL),
               ("cap", FaceTag.CAP))}  # fmt: skip
    report = {"contour_vertices": k, "faces": counts, "flipped": flipped,
              "volume_mm3": None if volume is None else abs(volume),
              "extension_mm": e, "validity": validity.as_json()}  # fmt: skip
    if not validity.passed:
        return Closure(None, VALIDITY_FAILED, report)
    out = MeshArrays.create(all_v, all_f.astype(np.int32), frame=Frame.F_ANAT,
                            face_tags=tags.astype(np.uint8))  # fmt: skip
    return Closure(out, None, report)


def warm_up() -> None:
    """Compile (or load from cache) the polygon kernels (X-06 §6.4)."""
    x = np.array([0.0, 2.0, 2.0, 1.0, 0.0])
    y = np.array([0.0, 0.0, 2.0, 1.0, 2.0])
    _simple_polygon(x, y)
    triangulate_polygon(x, y)
