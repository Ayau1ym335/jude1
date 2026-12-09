"""FN-KCP-04 One-sided vertex-to-surface distance statistics (ALG-41; FR-022, FR-179, FR-177).

The one deviation report shared by decimation, offset and smoothing.

- **Distances** (``vertex_distances``): d(a) = min over the triangles of B of ‖a - b‖ for every
  point a of A, with the kernel's shared BVH and its exact point-triangle primitive (ALG-33).
  Unsigned, in mm.
- **One-sided Hausdorff** (``one_sided_hausdorff``): h(A→B) = max_a d(a), sampled at the
  vertices of A. It is a **lower bound** of the continuous Hausdorff distance (FR-022
  definition); face sampling is post-MVP. The report names the point where the maximum is
  reached (the first such point on ties).
- **Field statistics** (``field_stats``): for any per-vertex field, per region (zone label) or
  for the whole set: n, min, max, mean and RMS = √(mean d²). Sums use ``math.fsum``, so the
  result does not depend on summation order, and the statistics of d + c are those of d shifted
  by c (min, max, mean) up to one rounding.

No tolerance is used anywhere. Preconditions: finite values; at least one point (the statistics
of nothing are undefined, so an empty set is a contract error).
"""

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.bvh import Bvh


@dataclass(frozen=True)
class FieldStats:
    n: int
    min: float
    max: float
    mean: float
    rms: float
    argmax: int  # index (into the whole field) of the first maximum

    def as_json(self) -> dict[str, Any]:
        return {"n": self.n, "min_mm": self.min, "max_mm": self.max, "mean_mm": self.mean,
                "rms_mm": self.rms, "argmax": self.argmax}  # fmt: skip


def _field(values: Any) -> NDArray[np.float64]:
    d = np.asarray(values, dtype=np.float64)
    if d.ndim != 1:
        raise KernelContractError(f"field: shape (n,) required, got {d.shape}")
    if d.size == 0:
        raise KernelContractError("field: at least one value is required")
    if not np.all(np.isfinite(d)):
        raise KernelContractError("field: values must be finite")
    return d


def _stats(d: NDArray[np.float64], index: NDArray[np.int64]) -> FieldStats:
    values = d.tolist()
    n = len(values)
    k = int(np.argmax(d))  # first maximum
    return FieldStats(
        n=n,
        min=float(d.min()),
        max=float(d[k]),
        mean=math.fsum(values) / n,
        rms=math.sqrt(math.fsum(v * v for v in values) / n),
        argmax=int(index[k]),
    )


def field_stats(values: Any, labels: Any = None) -> FieldStats | Mapping[int, FieldStats]:
    """Statistics of a per-vertex field: of the whole field, or per region label (ascending)."""
    d = _field(values)
    index = np.arange(d.size, dtype=np.int64)
    if labels is None:
        return _stats(d, index)
    lab = np.asarray(labels)
    if lab.shape != d.shape or not np.issubdtype(lab.dtype, np.integer):
        raise KernelContractError("labels: one integer per value required")
    return {int(r): _stats(d[lab == r], index[lab == r]) for r in np.unique(lab)}


def vertex_distances(points: Any, surface: Bvh) -> NDArray[np.float64]:
    """d(a) = min over the surface's triangles of ‖a - b‖, for each point (float64[n])."""
    if surface.F.shape[0] == 0:
        raise KernelContractError("surface: at least one face is required")
    hits = surface.closest_points(points)  # checks shape (n, 3) and finiteness
    out: NDArray[np.float64] = np.sqrt(hits.sqdist)
    out.setflags(write=False)
    return out


def one_sided_hausdorff(points: Any, surface: Bvh) -> FieldStats:
    """h(A→B) (``max``) with min, mean, RMS and the point of the maximum: vertex-sampled."""
    stats = field_stats(vertex_distances(points, surface))
    assert isinstance(stats, FieldStats)  # noqa: S101 - no labels given
    return stats
