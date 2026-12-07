"""FN-KAN-01 Closest-point snap to surface (ALG-33; FR-030, DATA-15, FR-071; IDR-10, TD-02).

Turns a picked hint (F_scan, mm) into an exact surface anchor on the full-resolution
scan_prepared mesh: the closest point over all triangles, found with the kernel's one shared
BVH (XC-SHR-02).

1. **Closest point.** Branch-and-bound over the BVH; on each candidate triangle the exact
   point-triangle closest point by Voronoi-region classification (Ericson 2005, §5.1.5), which
   also gives the feature: face, edge (AB, AC, BC) or vertex (A, B, C).
2. **Ties.** Among triangles at exactly the same squared distance the smallest face_id wins
   (ALG-33, the BVH's T14 rule). The FS wording "|Δd| < 1e-12 mm" is not applied as a band:
   a tolerance band is not transitive (near-ties chain), it would be an ad-hoc epsilon beside
   DEC-025, and the BVH, its brute-force oracle and the T14 truth all use exact equality.
3. **Anchor.** face_id, barycentric (u, v, w) of the face's corners (F[face] order),
   xyz = u·a + v·b + w·c and snap_distance_mm = ‖xyz - hint‖. ``evaluate_anchors`` recomputes
   xyz from (face, bary) with the same expression, so a stored anchor (DATA-15) evaluates
   bit-identically to the snapped point.

The snap distance is reported, never judged here: comparing it with the configured limit is
the caller's job (OQ-FS-14). Preconditions (contract errors otherwise): a non-empty mesh and
finite hints.
"""

from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.shared.bvh import (
    FEATURE_EDGE_AB,
    FEATURE_EDGE_AC,
    FEATURE_EDGE_BC,
    FEATURE_FACE,
    FEATURE_VERTEX_A,
    FEATURE_VERTEX_B,
    FEATURE_VERTEX_C,
    Bvh,
)

FEATURES: Final = {
    FEATURE_FACE: "face",
    FEATURE_EDGE_AB: "edge_ab",
    FEATURE_EDGE_AC: "edge_ac",
    FEATURE_EDGE_BC: "edge_bc",
    FEATURE_VERTEX_A: "vertex_a",
    FEATURE_VERTEX_B: "vertex_b",
    FEATURE_VERTEX_C: "vertex_c",
}


@dataclass(frozen=True)
class Anchor:
    """A surface anchor (DATA-15): the face, its barycentric weights and the point."""

    face_id: int
    bary: tuple[float, float, float]
    xyz_mm: tuple[float, float, float]
    snap_distance_mm: float
    feature: str  # face | edge_ab | edge_ac | edge_bc | vertex_a | vertex_b | vertex_c

    def as_json(self) -> dict[str, Any]:
        return {
            "face_id": self.face_id,
            "bary": list(self.bary),
            "xyz_mm": list(self.xyz_mm),
            "snap_distance_mm": self.snap_distance_mm,
            "feature": self.feature,
        }


def snap_all(bvh: Bvh, hints: Any) -> list[Anchor]:
    """FN-KAN-01 for hints ``float64[n, 3]``: one anchor per hint, in order."""
    if bvh.F.shape[0] == 0:
        raise KernelContractError("snap: the mesh has no faces (scan_prepared required)")
    hits = bvh.closest_points(hints)  # shape and finiteness are checked by the BVH
    q = np.ascontiguousarray(hints, dtype=np.float64)
    d = hits.point - q
    distance = np.sqrt(d[:, 0] * d[:, 0] + d[:, 1] * d[:, 1] + d[:, 2] * d[:, 2])
    return [
        Anchor(
            int(hits.face[i]),
            (float(hits.bary[i, 0]), float(hits.bary[i, 1]), float(hits.bary[i, 2])),
            (float(hits.point[i, 0]), float(hits.point[i, 1]), float(hits.point[i, 2])),
            float(distance[i]),
            FEATURES[int(hits.feature[i])],
        )
        for i in range(q.shape[0])
    ]


def snap_to_surface(bvh: Bvh, hint: Any) -> Anchor:
    """FN-KAN-01: the anchor of one hint ``float64[3]`` (mm, F_scan)."""
    h = np.asarray(hint, dtype=np.float64)
    if h.shape != (3,):
        raise KernelContractError(f"hint: shape (3,) required, got {h.shape}")
    return snap_all(bvh, h.reshape(1, 3))[0]


def evaluate_anchors(V: Any, F: Any, face: Any, bary: Any) -> NDArray[np.float64]:  # noqa: N803
    """x = u·a + v·b + w·c for stored anchors, with the snap's exact expression and order."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    fi = np.asarray(face, dtype=np.int64).reshape(-1)
    w = np.asarray(bary, dtype=np.float64).reshape(-1, 3)
    if fi.shape[0] != w.shape[0]:
        raise KernelContractError("face and bary: one row per anchor")
    if fi.size and (fi.min() < 0 or fi.max() >= f.shape[0]):
        raise KernelContractError("face: index out of range")
    a, b, c = v[f[fi, 0]], v[f[fi, 1]], v[f[fi, 2]]
    out: NDArray[np.float64] = w[:, 0:1] * a + w[:, 1:2] * b + w[:, 2:3] * c
    return out
