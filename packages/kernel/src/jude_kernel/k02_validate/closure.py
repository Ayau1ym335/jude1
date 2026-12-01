"""FN-KVL-06 Watertightness, volume and bounding box (ALG-12; FR-013, FR-080, FR-100).

Size and closure metrics of a mesh in its current frame:

1. **Watertight** ⇔ no boundary edges and no non-manifold edges (FN-KVL-01, ALG-07).
2. **Volume**, only when watertight, by the divergence theorem with the origin moved to the
   bounding-box centre o (ALG-12):

       V = (1/6) Σ_f (a - o)·((b - o) x (c - o))

   Moving the origin reduces cancellation: a translation by 10^4 mm changes V by less than
   1e-9 relative. The terms are summed with ``math.fsum``, which is correctly rounded and
   independent of face order. The triple products use the fixed-order arithmetic of
   ``shared.exact_order`` (no BLAS). V > 0 for an outward-oriented closed mesh (FN-KVL-04).
   An open or non-manifold mesh has no volume (None).
3. **Bounding box**: the per-axis minimum and maximum of the vertices, and the extents in mm.

FN-KVL-04 reports the volume per component, for orientation. This reports the whole mesh, for
size: a closed mesh of several closed components has the sum of their volumes.
"""

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k02_validate.topology import edge_topology
from jude_kernel.shared.exact_order import rowdot3

Vec3 = tuple[float, float, float]


@dataclass(frozen=True)
class ClosureMetrics:
    watertight: bool
    volume_mm3: float | None
    bbox_min: Vec3 | None
    bbox_max: Vec3 | None

    @property
    def extents_mm(self) -> Vec3 | None:
        if self.bbox_min is None or self.bbox_max is None:
            return None
        lo, hi = self.bbox_min, self.bbox_max
        return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])

    def as_json(self) -> dict[str, Any]:
        def vec(x: Vec3 | None) -> list[float] | None:
            return None if x is None else list(x)

        return {"watertight": self.watertight, "volume_mm3": self.volume_mm3,
                "bbox_min": vec(self.bbox_min), "bbox_max": vec(self.bbox_max),
                "extents_mm": vec(self.extents_mm)}  # fmt: skip


def closure_metrics(V: Any, F: Any) -> ClosureMetrics:  # noqa: N803 - DS-01
    """FN-KVL-06: watertight flag, volume (when watertight) and axis-aligned bounding box."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    if v.shape[0] == 0:
        return ClosureMetrics(False, None, None, None)
    lo, hi = v.min(axis=0), v.max(axis=0)
    box_min: Vec3 = (float(lo[0]), float(lo[1]), float(lo[2]))
    box_max: Vec3 = (float(hi[0]), float(hi[1]), float(hi[2]))
    topo = edge_topology(v, f)  # validates F
    watertight = f.shape[0] > 0 and topo.boundary_edges == 0 and topo.non_manifold_edges == 0
    if not watertight:
        return ClosureMetrics(False, None, box_min, box_max)
    o = (lo + hi) / 2.0
    corners = v[np.asarray(f, dtype=np.int64)] - o
    triple = rowdot3(corners[:, 0], np.cross(corners[:, 1], corners[:, 2]))
    volume = math.fsum(float(t) for t in triple) / 6.0
    return ClosureMetrics(True, volume, box_min, box_max)
