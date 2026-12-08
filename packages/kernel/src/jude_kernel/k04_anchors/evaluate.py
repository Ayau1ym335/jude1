"""FN-KAN-02 Evaluate anchor on a mesh (ALG-33; FR-030, FR-050, SAF-08; TD-02).

An anchor (DATA-15) is a face of scan_prepared and barycentric weights on it, made by FN-KAN-01.
Frames, zones and smoothing regions evaluate it on later meshes of the **same topology** (same
F), so it moves with the surface through topology-preserving ops.

1. **Topology check.** The anchor carries the topology hash of the mesh it was made on;
   the target mesh must have the same. Otherwise ANCHOR_TOPOLOGY_CHANGED: dependants are
   superseded (SAF-08), never silently transferred to another face (05 §3.7).
2. **Position:** x = u·V[a] + v·V[b] + w·V[c] with (a, b, c) = F[face_id], the very expression
   of the snap, so an anchor evaluated on its own mesh is bit-identical to the snapped point.

**Topology hash** (``topology_sha256``): SHA-256 of

    b"JTOP1" || uint64 LE n_vertices || uint64 LE n_faces || F int32 LE, row-major

Face order is part of it, because a face_id is a row of F; the vertex count is part of it
because a cleanup that drops vertices renumbers them. Coordinates are not: moving vertices
keeps the topology.
"""

from dataclasses import dataclass
import hashlib
import struct
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k04_anchors.snap import evaluate_anchors

ANCHOR_TOPOLOGY_CHANGED: Final = "ANCHOR_TOPOLOGY_CHANGED"
TOPOLOGY_MAGIC: Final = b"JTOP1"
_SHA_HEX_LEN: Final = 64


def topology_sha256(F: Any, n_vertices: int) -> str:  # noqa: N803 - DS-01
    """Hash of the connectivity: vertex count, face count and F (int32, in order)."""
    f = np.asarray(F)
    if f.dtype.kind not in "iu" or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError(f"F: integer (m, 3) required, got {f.dtype} {f.shape}")
    if isinstance(n_vertices, bool) or not isinstance(n_vertices, (int, np.integer)):
        raise KernelContractError("n_vertices: an integer is required")
    if n_vertices < 0 or (f.size and (int(f.min()) < 0 or int(f.max()) >= n_vertices)):
        raise KernelContractError("F: every index must satisfy 0 <= index < n_vertices")
    body = np.ascontiguousarray(f, dtype="<i4").tobytes(order="C")
    head = TOPOLOGY_MAGIC + struct.pack("<QQ", int(n_vertices), f.shape[0])
    return hashlib.sha256(head + body).hexdigest()


@dataclass(frozen=True)
class Evaluation:
    """Positions ``float64[k, 3]`` of the anchors, or ANCHOR_TOPOLOGY_CHANGED with both hashes."""

    xyz_mm: NDArray[np.float64] | None
    reason_code: str | None = None
    reference_topology_sha: str = ""
    target_topology_sha: str = ""


def evaluate_on_mesh(
    V: Any,  # noqa: N803 - DS-01
    F: Any,  # noqa: N803 - DS-01
    *,
    reference_topology_sha: str,
    face: Any,
    bary: Any,
) -> Evaluation:
    """FN-KAN-02: the anchors' positions on (V, F), if F is the anchors' reference topology."""
    if not (
        isinstance(reference_topology_sha, str) and len(reference_topology_sha) == _SHA_HEX_LEN
    ):
        raise KernelContractError("reference_topology_sha: 64 lower-case hex characters required")
    v = np.asarray(V)
    if v.dtype != np.float64 or v.ndim != 2 or v.shape[1] != 3:
        raise KernelContractError("V: float64 (n, 3) required")
    if not np.all(np.isfinite(v)):
        raise KernelContractError("V: values must be finite")
    w = np.asarray(bary, dtype=np.float64)
    if not np.all(np.isfinite(w)):
        raise KernelContractError("bary: values must be finite")
    target = topology_sha256(F, v.shape[0])
    if target != reference_topology_sha:
        return Evaluation(None, ANCHOR_TOPOLOGY_CHANGED, reference_topology_sha, target)
    xyz = evaluate_anchors(v, F, face, w)
    xyz.setflags(write=False)
    return Evaluation(xyz, None, reference_topology_sha, target)
