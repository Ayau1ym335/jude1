"""FN-KVL-02 Degenerate face detection (ALG-08; FR-013; IDR-22).

A face is degenerate when it has zero area, decided exactly (IDR-22, closing OQ-FS-13):

- **repeated index:** F[i, 0] = F[i, 1], F[i, 1] = F[i, 2] or F[i, 0] = F[i, 2];
- **exact collinearity:** three distinct vertices on one line. Three points are collinear in
  3-D iff orient2d is 0 in each of the three axis projections (xy, yz, zx). The signs come
  from the exact predicates (XC-SHR-01), so there is no area threshold: ε_area = 0. The
  result does not depend on scale or on rounding.

Slivers, which are thin but not zero-area faces, are not classified, because IDR-22 sets no
threshold. As a diagnostic only, the report gives the smallest interior angle over the
non-degenerate faces and the face where it occurs (float64, degrees).

The report contains:
- the counts (total, repeated index, collinear) and ``epsilon_area_mm2`` = 0;
- up to 100 sample face ids, ascending.

Face order does not change any count.
"""

from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.exact_order import rowdot3
from jude_kernel.shared.predicates import orient2d

EPSILON_AREA_MM2: Final = 0.0  # IDR-22: exact zero area, no tolerance
MAX_SAMPLES: Final = 100
_PROJECTIONS: Final = ((0, 1), (1, 2), (2, 0))


@dataclass(frozen=True)
class DegenerateReport:
    repeated_index: NDArray[np.int64]  # face ids, ascending
    collinear: NDArray[np.int64]  # face ids with three distinct collinear vertices, ascending
    min_angle_deg: float | None  # diagnostic over the non-degenerate faces
    min_angle_face: int | None
    samples: tuple[int, ...] = field(default=())

    @property
    def degenerate_faces(self) -> int:
        return int(self.repeated_index.shape[0] + self.collinear.shape[0])

    def as_json(self) -> dict[str, Any]:
        return {
            "degenerate_faces": self.degenerate_faces,
            "repeated_index_faces": int(self.repeated_index.shape[0]),
            "collinear_faces": int(self.collinear.shape[0]),
            "epsilon_area_mm2": EPSILON_AREA_MM2,
            "min_angle_deg": self.min_angle_deg,
            "min_angle_face": self.min_angle_face,
            "samples": list(self.samples),
        }


def _min_angles(corners: NDArray[np.float64]) -> NDArray[np.float64]:
    """Smallest interior angle of each face (radians), from atan2(|u x w|, u . w) per corner."""
    out = np.full(corners.shape[0], np.inf)
    for k in range(3):
        p, q, r = corners[:, k], corners[:, (k + 1) % 3], corners[:, (k + 2) % 3]
        u, w = q - p, r - p
        # an angle does not depend on edge length: scale each edge to max |component| = 1 so
        # that huge or tiny coordinates neither overflow nor underflow
        u = u / np.max(np.abs(u), axis=1, keepdims=True)
        w = w / np.max(np.abs(w), axis=1, keepdims=True)
        ang = np.arctan2(np.linalg.norm(np.cross(u, w), axis=1), rowdot3(u, w))
        out = np.minimum(out, ang)
    return out


def degenerate_faces(V: Any, F: Any) -> DegenerateReport:  # noqa: N803 - DS-01
    """FN-KVL-02: the faces of (V, F) with exactly zero area (IDR-22)."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    if f.size and (f.dtype.kind not in "iu" or int(f.min()) < 0 or int(f.max()) >= v.shape[0]):
        raise KernelContractError("F: integer indices within 0..n-1 required")
    if not np.all(np.isfinite(v)):
        raise KernelContractError("V: finite coordinates required (FN-KIO-05 refuses others)")
    f = f.astype(np.int64)
    repeated = (f[:, 0] == f[:, 1]) | (f[:, 1] == f[:, 2]) | (f[:, 0] == f[:, 2])
    collinear = np.zeros(f.shape[0], bool)
    rest = np.flatnonzero(~repeated)
    if rest.size:
        a, b, c = (v[f[rest, k]] for k in range(3))
        flat = np.ones(rest.size, bool)
        for x, y in _PROJECTIONS:
            flat &= orient2d(a[:, [x, y]], b[:, [x, y]], c[:, [x, y]]) == 0
        collinear[rest[flat]] = True
    rep_ids = np.flatnonzero(repeated)
    col_ids = np.flatnonzero(collinear)
    good = np.flatnonzero(~(repeated | collinear))
    min_deg: float | None = None
    min_face: int | None = None
    if good.size:
        angles = _min_angles(v[f[good]])
        k = int(np.argmin(angles))  # first occurrence: the smallest face id on a tie
        min_deg, min_face = float(np.degrees(angles[k])), int(good[k])
    samples = tuple(int(x) for x in np.sort(np.concatenate([rep_ids, col_ids]))[:MAX_SAMPLES])
    return DegenerateReport(rep_ids, col_ids, min_deg, min_face, samples)
