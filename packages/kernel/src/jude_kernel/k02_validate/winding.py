"""FN-KVL-04 Orientation consistency and outward test (ALG-10; FR-080, FR-013; IDR-30).

Detects inconsistent winding and tells whether the normals point outward. Nothing is
corrected: IDR-30 / ALG-22 allow no silent repair. When the report shows a problem, the
technician is offered the recorded op ``normalise_orientation`` (``reorientation_suggested``).

1. **Inconsistent edges.** A manifold interior edge (exactly two faces, ALG-07) must be
   traversed in opposite directions by its two faces. An edge that both faces traverse in
   the same direction is inconsistent; these are counted. A face whose winding is flipped
   inside a consistent closed mesh makes its 3 edges inconsistent.
2. **Components** are the sets of faces connected through manifold edges. A component is
   closed when none of its edges is a boundary edge or a non-manifold edge.
3. **Closed component:** signed volume V = (1/6) Σ_f (a - c̄)·((b - c̄) x (c - c̄)). The shift
   c̄ is the component's vertex mean: it makes the sum translation-invariant and reduces
   cancellation. The faces are summed with ``math.fsum``, which is correctly rounded and
   independent of order. Outward ⇔ V > 0.
4. **Open component:** an area-weighted radial alignment
   s = Σ_f A_f n̂_f·(c_f - c̄_A), with c̄_A the area-weighted centroid. ``outward_hint`` is
   s > 0, or None when s = 0. It is a heuristic, reported only (ALG-10).

Faces with a repeated vertex index are left out, as in FN-KVL-01 (FN-KVL-02 reports them).
"""

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k02_validate.topology import _find, _roots
from jude_kernel.shared.exact_order import rowdot3
from jude_kernel.shared.jit import kernel_jit


@dataclass(frozen=True)
class ComponentOrientation:
    faces: int
    closed: bool
    signed_volume_mm3: float | None  # closed components
    outward_hint: bool | None  # open components; None when undecided (s = 0)

    @property
    def outward(self) -> bool | None:
        """True / False when decided (V > 0, or the open hint); None when undecided."""
        if self.closed and self.signed_volume_mm3:
            return self.signed_volume_mm3 > 0
        return None if self.closed else self.outward_hint

    def as_json(self) -> dict[str, Any]:
        return {"faces": self.faces, "closed": self.closed,
                "signed_volume_mm3": self.signed_volume_mm3,
                "outward_hint": self.outward_hint}  # fmt: skip


@dataclass(frozen=True)
class OrientationReport:
    inconsistent_edges: int
    components: tuple[ComponentOrientation, ...]  # largest first, then by smallest face id

    @property
    def reorientation_suggested(self) -> bool:
        """IDR-30: inconsistent winding, or a component that is (or looks) inward-facing."""
        return self.inconsistent_edges > 0 or any(c.outward is False for c in self.components)

    def as_json(self) -> dict[str, Any]:
        return {
            "inconsistent_edges": self.inconsistent_edges,
            "components": [c.as_json() for c in self.components],
            "reorientation_suggested": self.reorientation_suggested,
        }


@kernel_jit
def _join(parent: Any, pairs: Any) -> None:
    for k in range(pairs.shape[0]):
        ra, rb = _find(parent, pairs[k, 0]), _find(parent, pairs[k, 1])
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)


def _components(m: int, pairs: NDArray[np.int64]) -> NDArray[np.int64]:
    """Union-find over faces joined by manifold edges; label = smallest face id of the set."""
    parent = np.arange(m, dtype=np.int64)
    _join(parent, pairs)
    label = np.empty(m, dtype=np.int64)
    _roots(parent, label)
    return label


def orientation(V: Any, F: Any) -> OrientationReport:  # noqa: N803 - DS-01
    """FN-KVL-04: inconsistent edges and, per component, the outward test."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    if f.size and (f.dtype.kind not in "iu" or int(f.min()) < 0 or int(f.max()) >= v.shape[0]):
        raise KernelContractError("F: integer indices within 0..n-1 required")
    f = f.astype(np.int64)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    m = f.shape[0]
    if m == 0:
        return OrientationReport(0, ())
    a, b = f.reshape(-1), np.roll(f, -1, axis=1).reshape(-1)
    face = np.repeat(np.arange(m, dtype=np.int64), 3)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    order = np.lexsort((face, hi, lo))
    lo_s, hi_s, fwd_s, face_s = lo[order], hi[order], (a < b)[order], face[order]
    starts = np.flatnonzero(np.r_[True, (lo_s[1:] != lo_s[:-1]) | (hi_s[1:] != hi_s[:-1])])
    counts = np.diff(np.r_[starts, lo_s.size])
    two = starts[counts == 2]
    inconsistent = int(np.sum(fwd_s[two] == fwd_s[two + 1]))
    pairs = np.stack([face_s[two], face_s[two + 1]], axis=1)
    open_face = np.zeros(m, bool)
    open_face[face_s[np.repeat(counts != 2, counts)]] = True  # boundary or non-manifold edge
    label = _components(m, pairs)
    comps = []
    for root in np.unique(label).tolist():
        ids = np.flatnonzero(label == root)
        comps.append((ids, not bool(open_face[ids].any())))
    comps.sort(key=lambda c: (-c[0].size, int(c[0][0])))
    return OrientationReport(inconsistent, tuple(_measure(v, f[ids], closed)
                                                 for ids, closed in comps))  # fmt: skip


def _measure(v: NDArray[np.float64], f: NDArray[np.int64], closed: bool) -> ComponentOrientation:
    used = np.unique(f)
    shift = v[used].mean(axis=0)
    a, b, c = (v[f[:, k]] - shift for k in range(3))
    if closed:
        triple = rowdot3(a, np.cross(b, c))
        volume = math.fsum(float(t) for t in triple) / 6.0
        return ComponentOrientation(f.shape[0], True, volume, None)
    area_vec = np.cross(b - a, c - a) / 2.0  # A_f n̂_f
    area = np.linalg.norm(area_vec, axis=1)
    centre = (a + b + c) / 3.0
    total = math.fsum(float(x) for x in area)
    if total == 0.0:
        return ComponentOrientation(f.shape[0], False, None, None)
    mean = np.array([math.fsum(float(x) for x in area * centre[:, k]) / total for k in range(3)])
    s = math.fsum(float(x) for x in rowdot3(area_vec, centre - mean))
    return ComponentOrientation(f.shape[0], False, None, None if s == 0 else s > 0)


def warm_up() -> None:
    """Compile (or load from cache) the union-find kernel (X-06 §6.4)."""
    orientation(np.eye(3), np.array([[0, 1, 2]], np.int32))
