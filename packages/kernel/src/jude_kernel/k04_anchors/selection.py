"""FN-UIX-05 region selection resolved on the full-resolution mesh (ALG-43 (a), ALG-33 context;
FR-020, FR-050, FR-179; TSK-UIX-05-B).

The viewer shows a display LOD; a brush or lasso stroke becomes a selection polygon in the
viewer's normalised device coordinates (NDC, x and y in [-1, 1]) together with the camera's
view-projection matrix. The server resolves it here against the **full-resolution** face ids,
so the stored selection never depends on the LOD.

1. **Centroid.** c_f = (a + b + c) / 3, elementwise in that order.
2. **Projection.** (x, y, z, w) = M · (c, 1) with the 4x4 view-projection matrix M (row-major),
   each component summed in the fixed order m_i0·cx + m_i1·cy + m_i2·cz + m_i3. A face whose
   w <= 0 (behind the camera) is never selected; otherwise ndc = (x / w, y / w).
3. **Inside test (exact).** A face is selected when its ndc point lies inside the polygon by
   the even-odd rule or on its boundary. Every decision is an exact ``orient2d_nb`` on the given
   doubles (no tolerance): an edge whose y-range straddles the point half-openly counts a
   crossing when the point lies left of an upward edge or right of a downward one; a point on
   an edge (orientation 0 within the edge's box) is inside. A self-crossing lasso is handled by
   the even-odd rule. Points outside the polygon's box are rejected by exact comparisons first,
   so only coordinates within [-1, 1] reach the predicates.
4. **Component pick.** ``component_faces``: every face in the connected component (FN-KVL-03,
   shared edges) of the picked face.

Results are face ids in ascending order, deterministic for given inputs. An empty result is a
valid answer (the caller adds no op, FS). Preconditions (contract errors otherwise): finite
arrays, a polygon of at least 3 points within [-1, 1], a finite 4x4 matrix.
"""

from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k02_validate.components import connected_components
from jude_kernel.shared.jit import kernel_jit
from jude_kernel.shared.predicates import OUT_OF_DOMAIN, orient2d_nb

MAX_POLYGON_POINTS: Final = 4096  # a contract bound on the request, not a geometric tolerance
DOMAIN_ERROR: Final = -1


def _f64(name: str, value: Any, shape: tuple[int | None, ...]) -> NDArray[np.float64]:
    arr = np.asarray(value, dtype=np.float64)
    if arr.ndim != len(shape) or any(s is not None and d != s for d, s in
                                     zip(arr.shape, shape, strict=True)):  # fmt: skip
        raise KernelContractError(f"{name}: shape {shape} required, got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise KernelContractError(f"{name}: finite values required")
    return arr


def project_centroids(
    V: Any,  # noqa: N803 - DS-01
    F: Any,  # noqa: N803
    view_projection: Any,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.bool_]]:
    """Steps 1-2: (ndc_x, ndc_y, in_front) per face."""
    v = _f64("V", V, (None, 3))
    f = np.asarray(F, dtype=np.int64)
    m = _f64("view_projection", view_projection, (4, 4))
    if f.ndim != 2 or f.shape[1] != 3 or (f.size and (f.min() < 0 or f.max() >= v.shape[0])):
        raise KernelContractError("F: (m, 3) vertex ids within 0..n-1 required")
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    cen = (a + b + c) / 3.0
    cx, cy, cz = cen[:, 0], cen[:, 1], cen[:, 2]

    def row(i: int) -> NDArray[np.float64]:
        out: NDArray[np.float64] = m[i, 0] * cx + m[i, 1] * cy + m[i, 2] * cz + m[i, 3]
        return out

    x, y, w = row(0), row(1), row(3)
    front = w > 0.0
    safe = np.where(front, w, 1.0)
    return np.where(front, x / safe, 0.0), np.where(front, y / safe, 0.0), front


@kernel_jit
def _inside(px: Any, py: Any, qx: Any, qy: Any, candidate: Any, out: Any) -> int:
    """Even-odd with a closed boundary, exact; DOMAIN_ERROR if a predicate leaves its domain."""
    k = qx.shape[0]
    for i in range(px.shape[0]):
        if not candidate[i]:
            continue
        x, y = px[i], py[i]
        inside = False
        boundary = False
        for e in range(k):
            ax, ay = qx[e], qy[e]
            bx, by = qx[(e + 1) % k], qy[(e + 1) % k]
            o = orient2d_nb(ax, ay, bx, by, x, y)
            if o == OUT_OF_DOMAIN:
                return DOMAIN_ERROR
            if (o == 0 and min(ax, bx) <= x <= max(ax, bx)
                    and min(ay, by) <= y <= max(ay, by)):  # fmt: skip
                boundary = True
                break
            if (ay > y) != (by > y):
                if (by > ay and o > 0) or (by < ay and o < 0):
                    inside = not inside
        out[i] = boundary or inside
    return 0


def select_in_polygon(
    V: Any,  # noqa: N803 - DS-01
    F: Any,  # noqa: N803
    view_projection: Any,
    polygon: Any,
) -> NDArray[np.int64]:
    """Face ids (ascending) whose projected centroid lies inside or on the polygon (NDC)."""
    poly = _f64("polygon", polygon, (None, 2))
    if not 3 <= poly.shape[0] <= MAX_POLYGON_POINTS:
        raise KernelContractError(f"polygon: 3..{MAX_POLYGON_POINTS} points required")
    if np.any(np.abs(poly) > 1.0):
        raise KernelContractError("polygon: normalised device coordinates within [-1, 1]")
    x, y, front = project_centroids(V, F, view_projection)
    qx, qy = np.ascontiguousarray(poly[:, 0]), np.ascontiguousarray(poly[:, 1])
    candidate = front & (x >= qx.min()) & (x <= qx.max()) & (y >= qy.min()) & (y <= qy.max())
    out = np.zeros(x.shape[0], dtype=np.bool_)
    if _inside(x, y, qx, qy, candidate, out) == DOMAIN_ERROR:  # pragma: no cover - |ndc| <= 1
        raise KernelContractError("a projected point is outside the predicates' exact domain")
    return np.flatnonzero(out).astype(np.int64)


def component_faces(V: Any, F: Any, face_id: int | np.integer[Any]) -> NDArray[np.int64]:  # noqa: N803
    """Step 4: the faces (ascending) of the connected component holding ``face_id``."""
    f = np.asarray(F, dtype=np.int64)
    if isinstance(face_id, bool) or not isinstance(face_id, int | np.integer) or not (
            0 <= face_id < f.shape[0]):  # fmt: skip
        raise KernelContractError("face_id: a face of the mesh required")
    labels = connected_components(V, f).labels
    return np.flatnonzero(labels == labels[int(face_id)]).astype(np.int64)


def warm_up() -> None:
    q = np.array([-0.5, 0.5, 0.5], dtype=np.float64)
    out = np.zeros(1, dtype=np.bool_)
    _inside(np.zeros(1), np.zeros(1), q, np.array([-0.5, -0.5, 0.5]), np.ones(1, np.bool_), out)
