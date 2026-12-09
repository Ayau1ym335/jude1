"""FN-KOP-02 Fill selected holes, ``cleanup.fill_holes`` (ALG-16, ALG-22, ALG-50; FR-021;
IDR-25, TD-06).

Closes the boundary loops the technician selects, up to a perimeter limit. The patch is invented
surface (RG-04): every new face is tagged SYNTHETIC, so measurements that cross it are flagged
(FN-KMS-06). Nothing else changes: the input's faces keep their order and coordinates, and the
loop vertices do not move. No loop is filled unless selected (ALG-22: no silent repair).

**Parameters**, all explicit (IDR-25; no defaults):
- ``loop_ids``: boundary loops of FN-KVL-01 on this op's input (its loop ids), sorted, unique;
  each must be a closed loop -> else PARAM_INVALID;
- ``max_perimeter_mm`` (P, FR-021): a selected loop longer than P is **left untouched** and
  reported as ``skipped_perimeter``;
- ``max_loop_vertices`` (n_max, TQ-12): the O(n³) triangulation is bounded; a selected loop with
  more vertices rejects the op, OP_REJECTED_LOOP_TOO_LARGE. n_max comes from BM-02 hole
  statistics; until then only test configurations can run the op (IDR-25);
- ``refine``, ``fair``: the optional stages; ``max_pairs``: the guard's work budget.

**Per loop** (Liepa 2003):
1. **Minimum-weight triangulation** by dynamic programming over the loop vertices (O(n³),
   numba): a triangle's weight is (largest dihedral deviation from its neighbours, area),
   compared lexicographically; the neighbours are the existing faces across loop edges and the
   sub-solutions' triangles. The deviation is the angle between unit normals, from ``atan2``.
   Ties keep the smallest split vertex, so the result is deterministic.
2. **Refinement** (``refine``): sigma(v) is the mean length of a loop vertex's two loop
   edges; a patch triangle is split at its centroid c, with sigma(c) the mean of its corners',
   when √2·‖c - v‖ exceeds both sigma(c) and sigma(v) for each corner v (Liepa's density
   criterion). After every split pass, interior patch edges are relaxed: an edge is flipped
   when the two angles opposite it sum to more than π, unless the flipped edge already exists.
   Passes repeat until
   no triangle splits; the relaxation of a pass stops when no edge flips or after as many
   flips as the patch has half-edges (a termination guard, not a tolerance).
3. **Fairing** (``fair``): the umbrella Laplacian L x = 0 over the patch's interior vertices,
   boundary fixed, solved per coordinate by conjugate gradients (numpy, sequential, so
   deterministic). It stops when the residual is within FILE_FIDELITY_MM (DEC-025) or after
   as many iterations as unknowns, where CG is exact in exact arithmetic.
4. **Orientation**: a patch triangle traverses each loop edge against the existing face on its
   other side, so the filled mesh is consistently oriented.

**Guard** (ALG-50, FN-KOP-13): the patch is appended (new vertices and faces after the input's),
and ``post_op_guard`` checks the new faces; a self-intersection or flipped face rejects the op
and no geometry is returned (SAF-09).
"""

from dataclasses import dataclass, field
import math
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import FaceTag, MeshArrays
from jude_kernel.core.tolerances import FILE_FIDELITY_MM
from jude_kernel.k02_validate.topology import edge_topology
from jude_kernel.k06_ops.guard import post_op_guard
from jude_kernel.shared.jit import kernel_jit

PARAM_INVALID: Final = "PARAM_INVALID"
LOOP_TOO_LARGE: Final = "OP_REJECTED_LOOP_TOO_LARGE"
FILLED: Final = "filled"
SKIPPED_PERIMETER: Final = "skipped_perimeter"
_SQRT2: Final = math.sqrt(2.0)


@dataclass(frozen=True)
class HoleFill:
    mesh: MeshArrays | None
    reason_code: str | None
    report: dict[str, Any] = field(default_factory=dict)


# --- 1. minimum-weight triangulation (numba) -----------------------------------------------------


@kernel_jit
def _normal(a: Any, b: Any, c: Any) -> Any:
    u0, u1, u2 = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    w0, w1, w2 = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    return (u1 * w2 - u2 * w1, u2 * w0 - u0 * w2, u0 * w1 - u1 * w0)


@kernel_jit
def _deviation(n: Any, m: Any) -> float:
    """Angle between two (unnormalised) normals, 0 = coplanar, π = folded back."""
    cx = n[1] * m[2] - n[2] * m[1]
    cy = n[2] * m[0] - n[0] * m[2]
    cz = n[0] * m[1] - n[1] * m[0]
    return math.atan2(math.sqrt(cx * cx + cy * cy + cz * cz),
                      n[0] * m[0] + n[1] * m[1] + n[2] * m[2])  # fmt: skip


@kernel_jit
def _mwt(p: Any, outside: Any, lam: Any) -> None:
    """Fill ``lam[i, k]`` (the split vertex of the interval i..k) for the loop p[0..n-1].

    The patch triangle on (i, m, k) is wound (k, m, i): against the loop's traversal, as the
    existing faces run along it. ``outside[j]`` is the normal of the existing face across the
    loop edge j -> j+1 (wound like that face)."""
    n = p.shape[0]
    wa = np.zeros((n, n))
    wr = np.zeros((n, n))
    for span in range(2, n):
        for i in range(0, n - span):
            k = i + span
            best_a, best_r, best_m = np.inf, np.inf, -1
            for m in range(i + 1, k):
                t = _normal(p[k], p[m], p[i])
                tx, ty, tz = t
                area = 0.5 * math.sqrt(tx * tx + ty * ty + tz * tz)
                if m == i + 1:
                    left = _deviation(t, outside[i])
                else:
                    j = lam[i, m]
                    left = _deviation(t, _normal(p[m], p[j], p[i]))
                if k == m + 1:
                    right = _deviation(t, outside[m])
                else:
                    j = lam[m, k]
                    right = _deviation(t, _normal(p[k], p[j], p[m]))
                ang = max(left, right, wa[i, m], wa[m, k])
                if i == 0 and k == n - 1:  # the closing edge n-1 -> 0 has an existing face too
                    ang = max(ang, _deviation(t, outside[n - 1]))
                r = area + wr[i, m] + wr[m, k]
                if ang < best_a or (ang == best_a and r < best_r):
                    best_a, best_r, best_m = ang, r, m
            wa[i, k], wr[i, k], lam[i, k] = best_a, best_r, best_m


def triangulate_loop(p: NDArray[np.float64], outside: NDArray[np.float64]) -> NDArray[np.int64]:
    """The n - 2 patch triangles over loop positions 0..n-1, wound against the loop."""
    n = p.shape[0]
    lam = np.full((n, n), -1, np.int64)
    _mwt(np.ascontiguousarray(p), np.ascontiguousarray(outside), lam)
    tris, stack = [], [(0, n - 1)]
    while stack:
        i, k = stack.pop()
        if k - i < 2:
            continue
        m = int(lam[i, k])
        tris.append((k, m, i))
        stack += [(i, m), (m, k)]
    return np.array(sorted(tris), np.int64).reshape(-1, 3)


# --- 2. refinement -------------------------------------------------------------------------------


def _norm(x: NDArray[np.float64]) -> float:
    return math.sqrt(float(x[0]) ** 2 + float(x[1]) ** 2 + float(x[2]) ** 2)


def _angle(at: NDArray[np.float64], a: NDArray[np.float64], b: NDArray[np.float64]) -> float:
    u, w = a - at, b - at
    c = np.cross(u, w)
    return math.atan2(_norm(c), float(u[0] * w[0] + u[1] * w[1] + u[2] * w[2]))


def _relax(pts: list[NDArray[np.float64]], tris: list[list[int]], boundary: set[tuple[int, int]],
           ) -> None:  # fmt: skip
    """Flip interior patch edges whose opposite angles sum to more than π."""
    for _sweep in range(max(1, 3 * len(tris))):
        flipped = False
        edges: dict[tuple[int, int], int] = {}
        for t, (a, b, c) in enumerate(tris):
            for u, v in ((a, b), (b, c), (c, a)):
                edges[(u, v)] = t
        for (a, b), t1 in sorted(edges.items()):
            if a > b or (a, b) in boundary or (b, a) in boundary or (b, a) not in edges:
                continue
            t2 = edges[(b, a)]
            if t1 == t2:
                continue
            c = next(x for x in tris[t1] if x not in (a, b))
            d = next(x for x in tris[t2] if x not in (a, b))
            if (c, d) in edges or (d, c) in edges or c == d:
                continue
            if _angle(pts[c], pts[a], pts[b]) + _angle(pts[d], pts[a], pts[b]) > math.pi:
                # (a, b, c) + (b, a, d) -> (c, a, d) + (d, b, c), same orientation
                tris[t1], tris[t2] = [c, a, d], [d, b, c]
                flipped = True
                break  # the edge map is stale: start the sweep again
        if not flipped:
            return


def refine_patch(
    pts: list[NDArray[np.float64]], tris: list[list[int]], sigma: list[float],
    boundary: set[tuple[int, int]],
) -> None:  # fmt: skip
    """Liepa's density refinement, in place: new vertices are appended to ``pts``."""
    while True:
        out: list[list[int]] = []
        split = False
        for a, b, c in tris:
            centre = (pts[a] + pts[b] + pts[c]) / 3.0
            s = (sigma[a] + sigma[b] + sigma[c]) / 3.0
            if all(_SQRT2 * _norm(centre - pts[v]) > max(s, sigma[v]) for v in (a, b, c)):
                pts.append(centre)
                sigma.append(s)
                q = len(pts) - 1
                out += [[a, b, q], [b, c, q], [c, a, q]]
                split = True
            else:
                out.append([a, b, c])
        tris[:] = out
        if not split:
            return
        _relax(pts, tris, boundary)


# --- 3. fairing ----------------------------------------------------------------------------------


def fair_patch(pts: list[NDArray[np.float64]], tris: list[list[int]], n_fixed: int) -> None:
    """Umbrella Laplacian on the interior vertices (index >= n_fixed), boundary fixed, CG."""
    p = len(pts) - n_fixed
    if p <= 0:
        return
    nbrs: list[set[int]] = [set() for _ in range(len(pts))]
    for a, b, c in tris:
        nbrs[a] |= {b, c}
        nbrs[b] |= {a, c}
        nbrs[c] |= {a, b}
    X = np.array(pts)  # noqa: N806
    for axis in range(3):
        rhs = np.zeros(p)
        for i in range(p):
            v = n_fixed + i
            rhs[i] = math.fsum(float(X[u, axis]) for u in sorted(nbrs[v]) if u < n_fixed)

        def apply(x: NDArray[np.float64]) -> NDArray[np.float64]:
            y = np.empty(p)
            for i in range(p):
                v = n_fixed + i
                inner = [x[u - n_fixed] for u in sorted(nbrs[v]) if u >= n_fixed]
                y[i] = len(nbrs[v]) * x[i] - math.fsum(inner)
            return y

        x = X[n_fixed:, axis].copy()
        r = rhs - apply(x)
        d = r.copy()
        rr = math.fsum(float(t) * float(t) for t in r)
        for _it in range(p):
            if float(np.max(np.abs(r))) <= FILE_FIDELITY_MM:
                break
            ad = apply(d)
            alpha = rr / math.fsum(float(s) * float(t) for s, t in zip(d, ad, strict=True))
            x = x + alpha * d
            r = r - alpha * ad
            rr_new = math.fsum(float(t) * float(t) for t in r)
            d = r + (rr_new / rr) * d
            rr = rr_new
        X[n_fixed:, axis] = x
    for i in range(p):
        pts[n_fixed + i] = X[n_fixed + i].copy()


# --- the operation -------------------------------------------------------------------------------


def _invalid(pointer: str, problem: str) -> HoleFill:
    return HoleFill(None, PARAM_INVALID, {"pointer": pointer, "problem": problem})


def _check_ids(loop_ids: Any, n_loops: int) -> HoleFill | list[int]:
    ids = list(loop_ids)
    if not ids:
        return _invalid("/loop_ids", "empty")
    for i, lid in enumerate(ids):
        if isinstance(lid, bool) or not isinstance(lid, (int, np.integer)):
            return _invalid(f"/loop_ids/{i}", "not an integer")
        if not 0 <= lid < n_loops:
            return _invalid(f"/loop_ids/{i}", f"no boundary loop {lid}")
        if i and lid <= ids[i - 1]:
            return _invalid(f"/loop_ids/{i}", "not strictly increasing")
    return [int(x) for x in ids]


def fill_holes(
    mesh: MeshArrays,
    *,
    loop_ids: Any,
    max_perimeter_mm: float,
    max_loop_vertices: int,
    refine: bool,
    fair: bool,
    max_pairs: int,
) -> HoleFill:
    """FN-KOP-02: the mesh with the selected loops closed, or the reason it is not."""
    if not (isinstance(max_perimeter_mm, (int, float)) and max_perimeter_mm > 0
            and math.isfinite(max_perimeter_mm)):  # fmt: skip
        raise KernelContractError("max_perimeter_mm: a positive limit is required (no default)")
    if isinstance(max_loop_vertices, bool) or not isinstance(max_loop_vertices, int) \
            or max_loop_vertices < 3:  # fmt: skip
        raise KernelContractError("max_loop_vertices: n_max >= 3 is required (no default)")
    if mesh.vertex_attrs:  # per-vertex values are unknown on invented surface: never guessed
        raise KernelContractError("fill_holes: meshes with vertex attributes are not supported")
    v_in, f_in = mesh.V, mesh.F.astype(np.int64)
    topo = edge_topology(v_in, f_in)
    ids = _check_ids(loop_ids, len(topo.loops))
    if isinstance(ids, HoleFill):
        return ids
    loops = {lp.id: lp for lp in topo.loops}
    for i, lid in enumerate(ids):
        if not loops[lid].closed:
            return _invalid(f"/loop_ids/{i}", f"loop {lid} is not closed")

    # the third vertex of the existing face on each directed boundary half-edge
    third: dict[tuple[int, int], int] = {}
    for a, b, c in f_in.tolist():
        third[(a, b)], third[(b, c)], third[(c, a)] = c, a, b

    pts: list[NDArray[np.float64]] = []
    new_faces: list[list[int]] = []
    per_loop: list[dict[str, Any]] = []
    n_in = v_in.shape[0]
    for lid in ids:
        loop = loops[lid]
        verts = list(loop.vertices)
        n = len(verts)
        entry: dict[str, Any] = {"loop_id": lid, "n_vertices": n,
                                 "perimeter_mm": loop.perimeter_mm}  # fmt: skip
        if loop.perimeter_mm > max_perimeter_mm:
            per_loop.append({**entry, "status": SKIPPED_PERIMETER})
            continue
        if n > max_loop_vertices:
            return HoleFill(None, LOOP_TOO_LARGE, {**entry, "max_loop_vertices": max_loop_vertices})
        p = v_in[verts]
        outside = np.array([np.cross(v_in[verts[(j + 1) % n]] - v_in[verts[j]],
                                     v_in[third[(verts[j], verts[(j + 1) % n])]] - v_in[verts[j]])
                            for j in range(n)])  # fmt: skip
        local_pts = [p[j].copy() for j in range(n)]
        local = [list(t) for t in triangulate_loop(p, outside).tolist()]
        if refine:
            sigma = [(_norm(p[j] - p[j - 1]) + _norm(p[(j + 1) % n] - p[j])) / 2
                     for j in range(n)]  # fmt: skip
            boundary = {((j + 1) % n, j) for j in range(n)}  # patch side of each loop edge
            refine_patch(local_pts, local, [float(s) for s in sigma], boundary)
        if fair:
            fair_patch(local_pts, local, n)
        # map local indices: 0..n-1 are the loop vertices, the rest are new
        base = n_in + len(pts)
        index = verts + [base + i for i in range(len(local_pts) - n)]
        pts += local_pts[n:]
        new_faces += [[index[a], index[b], index[c]] for a, b, c in local]
        per_loop.append({**entry, "status": FILLED, "patch_faces": len(local),
                         "patch_vertices": len(local_pts) - n})  # fmt: skip

    report: dict[str, Any] = {"loops": per_loop, "synthetic_faces": len(new_faces),
                              "new_vertices": len(pts)}  # fmt: skip
    if not new_faces:
        return HoleFill(mesh, None, report)  # every selected loop was over the limit
    v_out = np.vstack([v_in, np.array(pts).reshape(-1, 3)])
    f_out = np.vstack([f_in, np.array(new_faces, np.int64)])
    guard = post_op_guard(v_in, f_in, v_out, f_out, max_pairs=max_pairs)
    report["guard"] = guard.as_json()
    if not guard.passed:
        assert guard.reason_code is not None  # noqa: S101 - GuardReport contract
        return HoleFill(None, guard.reason_code, report)
    old_tags = (mesh.face_tags if mesh.face_tags is not None
                else np.zeros(f_in.shape[0], np.uint8))  # fmt: skip
    tags = np.concatenate([old_tags, np.full(len(new_faces), int(FaceTag.SYNTHETIC), np.uint8)])
    out = MeshArrays.create(v_out, f_out, frame=mesh.frame, face_tags=tags,
                            display_only=mesh.display_only)  # fmt: skip
    return HoleFill(out, None, report)


def warm_up() -> None:
    """Compile (or load from cache) the triangulation kernel (X-06 §6.4)."""
    p = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]])
    triangulate_loop(p, np.tile([0.0, 0.0, -1.0], (4, 1)))
