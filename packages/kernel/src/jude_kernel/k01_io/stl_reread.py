"""FN-KIO-07 Re-read the exported file and compare (ALG-06 steps 5-7; FR-102, VER-06, DATA-06).

Detects a corrupted or wrongly written export before release. The written bytes, read back from
storage, are compared with the in-app geometry that was exported (F_export):

1. **Re-read** the triangle count and the corners with a reader independent of FN-KIO-02.
   FN-KIO-02 parses through a structured record dtype; this reader slices the raw 50-byte
   records and views bytes 12..48 of each as little-endian float32.
2. **Compare** the count with the mesh's face count M.
3. **For each face i and corner j**, δ = ‖T_file[i, j] - V[F[i, j]]‖₂, in float64. Corners
   are compared in face order, so a changed winding (orientation) or a mirrored copy
   (laterality, VER-03) fails as a deviation.
4. **Pass** ⇔ the counts are equal ∧ max δ ≤ τ ∧ the SHA-256 of the bytes equals the SHA
   recorded at write time. τ is the DEC-025 file-fidelity tolerance, 1e-4 mm
   (``FILE_FIDELITY_MM``). The expected max δ is the float32 rounding of the writer: at most
   7.6e-6 mm for coordinates up to 128 mm.

Any mismatch gives ``passed = False``: a size that does not match the count, a different
count, a non-finite coordinate, a deviation above τ, or a different SHA. The export is then
marked failed and not released (FN-EXP-02). ``max_vertex_deviation_mm`` is None when the
corners cannot be compared (unreadable size, different count, non-finite value).
"""

from dataclasses import dataclass
import hashlib
from typing import Any, Final

import numpy as np

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import Frame, MeshArrays
from jude_kernel.core.tolerances import FILE_FIDELITY_MM

HEADER: Final = 80
RECORD_BYTES: Final = 50
CORNERS: Final = slice(12, 48)  # bytes of the 9 vertex float32 values in a record


@dataclass(frozen=True)
class ReimportResult:
    """The FN-KIO-07 re-import result (manifest ``reimport_check`` plus ``sha_equal``)."""

    passed: bool
    size_ok: bool  # the file size is 84 + 50 n for its declared count n
    triangle_count_equal: bool
    within_tolerance: bool | None  # None: corners not compared (size or count mismatch)
    max_vertex_deviation_mm: float | None
    sha_equal: bool
    tolerance_mm: float
    detail: str = ""

    def as_json(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "triangle_count_equal": self.triangle_count_equal,
            "max_vertex_deviation_mm": self.max_vertex_deviation_mm,
            "sha_equal": self.sha_equal,
            "tolerance_mm": self.tolerance_mm,
        }


def reread_corners(data: bytes) -> tuple[int, np.ndarray[Any, np.dtype[np.float32]] | None]:
    """(declared count, corners float32[n, 3, 3]); corners None when the size does not fit."""
    if len(data) < HEADER + 4:
        return -1, None
    n = int.from_bytes(data[HEADER : HEADER + 4], "little")
    if len(data) != HEADER + 4 + RECORD_BYTES * n:
        return n, None
    raw = np.frombuffer(data, dtype=np.uint8, offset=HEADER + 4).reshape(n, RECORD_BYTES)
    corners = np.ascontiguousarray(raw[:, CORNERS]).view("<f4").reshape(n, 3, 3)
    return n, corners


def compare_export(data: bytes, mesh: MeshArrays, *, recorded_sha256: str) -> ReimportResult:
    """FN-KIO-07: re-read ``data`` and compare it with ``mesh`` and the SHA recorded at write."""
    if not isinstance(data, bytes | bytearray):
        raise KernelContractError("data: the stored export bytes are required")
    if mesh.frame is not Frame.F_EXPORT or mesh.display_only:
        raise KernelContractError("mesh: the exported kernel mesh in F_export is required")
    if not (isinstance(recorded_sha256, str) and len(recorded_sha256) == 64):
        raise KernelContractError("recorded_sha256: the 64-hex SHA recorded at write is required")
    sha_equal = hashlib.sha256(data).hexdigest() == recorded_sha256
    n, corners = reread_corners(bytes(data))
    count_equal = n == mesh.n_faces
    tau = FILE_FIDELITY_MM

    def result(ok: bool | None, dev: float | None, detail: str) -> ReimportResult:
        size_ok = corners is not None
        passed = size_ok and count_equal and ok is True and sha_equal
        if not detail and not passed:
            detail = "SHA-256 of the stored bytes differs from the SHA recorded at write"
        return ReimportResult(passed, size_ok, count_equal, ok, dev, sha_equal, tau, detail)

    if corners is None:
        return result(None, None, f"size {len(data)} bytes does not fit {n} triangles")
    if not count_equal:
        return result(None, None, f"{n} triangles in the file, {mesh.n_faces} in the model")
    if not np.all(np.isfinite(corners)):
        return result(False, None, "non-finite coordinate in the file")
    app = mesh.V[mesh.F]  # (M, 3, 3) float64, corners in face order
    delta = np.sqrt(np.sum((corners.astype(np.float64) - app) ** 2, axis=2))
    dev = float(delta.max()) if delta.size else 0.0
    if dev > tau:
        return result(False, dev, f"max vertex deviation {dev!r} mm > {tau} mm")
    return result(True, dev, "")
