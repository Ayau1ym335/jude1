"""FN-KOP-05 Vertex normals (ALG-14; FR-177, FR-050, SAF-10; IDR-20, TD-10).

The one definition of vertex normals that offsets, zones and sign checks use: angle-weighted
(Thürmer-Wüthrich), float64, summed in face order, so the result is bit-identical run to run.

1. **Face normals:** n_f = (b - a) x (c - a), normalised. A face with zero area contributes
   nothing (n_f = 0); no threshold decides that, only an exact zero.
2. **Corner angles:** alpha at each corner from ``atan2(‖(b - a) x (c - a)‖, u · w)`` with u, w the
   corner's two edges (stable for any angle; the cross length is twice the face area at every
   corner).
3. **Sum and normalise:** n_v = Σ_f alpha_{f,v} n_f over the faces of v, added with ``np.add.at``
   in face order (face 0 corners 0, 1, 2, then face 1, ...), then divided by its length.
4. **Undefined:** a vertex of some face whose sum has length < ``UNDEFINED_BELOW`` (1e-12, the
   FS value of FN-KOP-05 step 3; dimensionless, since the weights are angles) makes the whole
   computation NORMAL_UNDEFINED, and an op that needs normals is rejected. The FS processing
   algorithm and error handling are followed here; the "area-weighted fallback, flagged" of the
   ALG-14 design text is **not** applied, because a silent fallback would change offset
   directions without a decision (SAF-10).
5. A vertex that no face uses gets the zero vector and is counted as ``isolated``; it is not
   an error (no op moves it).

Precondition (the caller's): consistently oriented faces (FN-KVL-04). Flipping every face flips
every normal exactly.
"""

from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError

NORMAL_UNDEFINED: Final = "NORMAL_UNDEFINED"
UNDEFINED_BELOW: Final = 1e-12  # FS FN-KOP-05 step 3 (not a DEC-025 accuracy tolerance)
MAX_SAMPLES: Final = 100


@dataclass(frozen=True)
class VertexNormals:
    """Unit normals ``float64[N, 3]`` (read-only), or ``reason_code`` NORMAL_UNDEFINED.

    ``report``: ``isolated`` (vertices in no face, zero normal), ``degenerate_faces`` (zero
    area, no contribution), and when undefined ``n_undefined`` and up to 100 ``undefined``
    vertex indices in ascending order."""

    normals: NDArray[np.float64] | None
    reason_code: str | None = None
    report: dict[str, Any] = field(default_factory=dict)


def _check(v: Any, f: Any) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    vv = np.asarray(v)
    ff = np.asarray(f)
    if vv.dtype != np.float64 or vv.ndim != 2 or vv.shape[1] != 3:
        raise KernelContractError("V: float64[N, 3] required")
    if not np.issubdtype(ff.dtype, np.integer) or ff.ndim != 2 or ff.shape[1] != 3:
        raise KernelContractError("F: integer[M, 3] required")
    if not np.all(np.isfinite(vv)):
        raise KernelContractError("V: finite coordinates required")
    if ff.size and (ff.min() < 0 or ff.max() >= vv.shape[0]):
        raise KernelContractError("F: vertex index out of range")
    return vv, ff.astype(np.int64, copy=False)


def vertex_normals(v: Any, f: Any) -> VertexNormals:
    """FN-KOP-05: angle-weighted unit vertex normals of a consistently oriented mesh."""
    vv, ff = _check(v, f)
    n_v, m = vv.shape[0], ff.shape[0]
    a, b, c = vv[ff[:, 0]], vv[ff[:, 1]], vv[ff[:, 2]]
    cross = np.cross(b - a, c - a)
    twice_area = np.sqrt(cross[:, 0] * cross[:, 0] + cross[:, 1] * cross[:, 1]
                         + cross[:, 2] * cross[:, 2])  # fmt: skip
    degenerate = twice_area == 0.0
    unit = np.zeros_like(cross)
    unit[~degenerate] = cross[~degenerate] / twice_area[~degenerate, None]

    def dot(p: NDArray[np.float64], q: NDArray[np.float64]) -> NDArray[np.float64]:
        out: NDArray[np.float64] = p[:, 0] * q[:, 0] + p[:, 1] * q[:, 1] + p[:, 2] * q[:, 2]
        return out

    angles = np.stack(
        [
            np.arctan2(twice_area, dot(b - a, c - a)),
            np.arctan2(twice_area, dot(c - b, a - b)),
            np.arctan2(twice_area, dot(a - c, b - c)),
        ],
        axis=1,
    )  # (m, 3): corner k of face j
    contributions = (angles[:, :, None] * unit[:, None, :]).reshape(3 * m, 3)
    total = np.zeros((n_v, 3), np.float64)
    np.add.at(total, ff.reshape(-1), contributions)  # face order: f0c0, f0c1, f0c2, f1c0, ...

    used = np.zeros(n_v, bool)
    used[ff.reshape(-1)] = True
    length = np.sqrt(total[:, 0] * total[:, 0] + total[:, 1] * total[:, 1]
                     + total[:, 2] * total[:, 2])  # fmt: skip
    report: dict[str, Any] = {
        "isolated": int(n_v - used.sum()),
        "degenerate_faces": int(degenerate.sum()),
    }
    undefined = np.flatnonzero(used & (length < UNDEFINED_BELOW))
    if undefined.size:
        report |= {
            "n_undefined": int(undefined.size),
            "undefined": undefined[:MAX_SAMPLES].tolist(),
        }
        return VertexNormals(None, NORMAL_UNDEFINED, report)
    normals = np.zeros_like(total)
    normals[used] = total[used] / length[used, None]
    normals.setflags(write=False)
    return VertexNormals(normals, None, report)
