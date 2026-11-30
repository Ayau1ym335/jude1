"""FN-KOP-04 Display LOD generation (ALG-17 family, ALG-56; NFR-02, NFR-03; IDR-12, X-01).

A browser-sized copy of a mesh, for viewing only.

**INV-10.** The result is flagged ``display_only``. The kernel's input validator (IF-03 runner,
replay cache) refuses display_only meshes, so a LOD can never become kernel input.

**Steps:**
1. If the mesh has no more faces than ``target_faces``, nothing is decimated.
2. Otherwise the mesh is decimated with fast-simplification 0.2.0, the quadric-error collapse
   chosen by IDR-12 and accepted in X-01 (deterministic across hosts, TQ-07). The face count
   is set with ``target_count``. The **border is locked** (``preserve_border``, ALG-17's
   boundary-edge lock): an open scan keeps its rim and holes. Without the lock, a 50 %
   decimation of the T2 caps shrank the rim from 627 to 521 mm, and a hole closed at 5 %.
   Because border vertices stay, a mesh whose boundary alone needs more than ``target_faces``
   faces stays above the target.
3. An optional per-vertex scalar field is carried to each LOD vertex from its nearest source
   vertex. The query is exact through the shared BVH (XC-SHR-02), with each source vertex as
   a point-triangle; on ties the smallest vertex id wins.
4. The output is encoded as jude-mesh/1 (DS-14, little-endian): a 16-byte header, then the
   arrays.

       "JMSH" | u16 version = 1 | u16 flags (bit 0: scalar present) | u32 nV | u32 nF
       float32[nV*3] positions (mm, the mesh's frame: F_anat when available)
       uint32[nF*3] faces
       float32[nV] scalar (only when flag bit 0 is set)

No positions are quantised beyond float32 (ALG-56). The face budget is the deployment's
display budget (NFR-02/03, still TBD), so it has no default here.
"""

from dataclasses import dataclass
import struct
from typing import Any, Final

import fast_simplification
import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import MeshArrays
from jude_kernel.shared.bvh import build_bvh

MAGIC: Final = b"JMSH"
VERSION: Final = 1
FLAG_SCALAR: Final = 1
HEADER: Final = struct.Struct("<4sHHII")  # 16 bytes


@dataclass(frozen=True)
class DisplayLod:
    mesh: MeshArrays  # display_only = True
    scalar: NDArray[np.float64] | None
    decimated: bool
    source_faces: int

    def encode(self) -> bytes:
        return encode_display_mesh(self.mesh, self.scalar)


def encode_display_mesh(mesh: MeshArrays, scalar: NDArray[np.float64] | None = None) -> bytes:
    """jude-mesh/1 bytes (DS-14)."""
    flags = FLAG_SCALAR if scalar is not None else 0
    out = [HEADER.pack(MAGIC, VERSION, flags, mesh.n_vertices, mesh.n_faces),
           mesh.V.astype("<f4").tobytes(), mesh.F.astype("<u4").tobytes()]  # fmt: skip
    if scalar is not None:
        if scalar.shape != (mesh.n_vertices,):
            raise KernelContractError("scalar: one value per vertex required")
        out.append(np.asarray(scalar, dtype="<f4").tobytes())
    return b"".join(out)


def decode_display_mesh(data: bytes) -> tuple[NDArray[np.float32], NDArray[np.uint32],
                                              NDArray[np.float32] | None]:  # fmt: skip
    """(positions float32[nV,3], faces uint32[nF,3], scalar float32[nV] or None)."""
    if len(data) < HEADER.size:
        raise KernelContractError("jude-mesh/1: shorter than its 16-byte header")
    magic, version, flags, nv, nf = HEADER.unpack_from(data)
    if magic != MAGIC or version != VERSION or flags & ~FLAG_SCALAR:
        raise KernelContractError("jude-mesh/1: unknown magic, version or flags")
    size = HEADER.size + 12 * nv + 12 * nf + (4 * nv if flags & FLAG_SCALAR else 0)
    if len(data) != size:
        raise KernelContractError(f"jude-mesh/1: {len(data)} bytes, expected {size}")
    o = HEADER.size
    pos = np.frombuffer(data, "<f4", 3 * nv, o).reshape(nv, 3)
    faces = np.frombuffer(data, "<u4", 3 * nf, o + 12 * nv).reshape(nf, 3)
    scalar = np.frombuffer(data, "<f4", nv, o + 12 * nv + 12 * nf) if flags & FLAG_SCALAR else None
    return pos, faces, scalar


def _nearest_source_vertex(
    source: NDArray[np.float64], points: NDArray[np.float64]
) -> NDArray[np.int64]:
    n = source.shape[0]
    point_faces = np.repeat(np.arange(n, dtype=np.int32)[:, None], 3, axis=1)  # [i, i, i]
    hits = build_bvh(np.array(source), point_faces).closest_points(points)
    return hits.face.astype(np.int64)  # face id = vertex id; ties: smallest id


def display_lod(mesh: MeshArrays, *, target_faces: int, scalar: Any = None) -> DisplayLod:
    """FN-KOP-04: a display_only copy with at most ``target_faces`` faces (when decimated)."""
    if isinstance(target_faces, bool) or not isinstance(target_faces, int):
        raise KernelContractError("target_faces: the configured display budget is required")
    if target_faces < 1:
        raise KernelContractError("target_faces: at least 1 required")
    if mesh.display_only:
        raise KernelContractError("a display_only mesh cannot be decimated again (INV-10)")
    field = None if scalar is None else np.asarray(scalar, dtype=np.float64)
    if field is not None and field.shape != (mesh.n_vertices,):
        raise KernelContractError("scalar: one value per source vertex required")
    if mesh.n_faces <= target_faces:
        lod = MeshArrays.create(mesh.V, mesh.F, frame=mesh.frame, display_only=True)
        return DisplayLod(lod, field, False, mesh.n_faces)
    v, f = fast_simplification.simplify(np.array(mesh.V, dtype=np.float64),
                                        np.array(mesh.F, dtype=np.int32),
                                        target_count=target_faces,
                                        preserve_border=True)  # fmt: skip
    lod = MeshArrays.create(np.asarray(v, np.float64), np.asarray(f, np.int64),
                            frame=mesh.frame, display_only=True)  # fmt: skip
    carried = None if field is None else field[_nearest_source_vertex(mesh.V, lod.V)]
    return DisplayLod(lod, carried, True, mesh.n_faces)
