"""FN-KOP-01 Remove faces, ``cleanup.remove_faces`` (ALG-15, ALG-22; FR-020, FR-023, DATA-16).

Deletes selected non-head regions as a recorded, reproducible operation (no silent repair,
ALG-22). The face ids come from the UI selection or from the component labels of FN-KVL-03
(ALG-09) and always refer to **this op's input mesh**, so replaying the op list gives the same
geometry.

1. **Check** the ids: a non-empty, strictly increasing list of integers in [0, m) (sorted and
   unique, so the recorded parameters have one canonical form) -> else PARAM_INVALID with the
   first offending position.
2. **Keep** every face not listed, in input order. Removing every face is OP_REJECTED_EMPTY
   (an op never produces an empty mesh).
3. **Compact** the vertices: keep those used by a kept face, in input order, and renumber the
   kept faces. Coordinates are copied bit for bit; face tags follow their faces and vertex
   attributes their vertices; frame and display flag are unchanged.
4. **Record** the removed set (input face ids, DATA-16) with the counts in the report.

Nothing moves, so no face can flip and no new intersection can appear: the post-op guard
(FN-KOP-13), whose comparison assumes the input's faces as a prefix of the output, is not
needed for this op.
"""

from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np

from jude_kernel.core.mesh import MeshArrays

PARAM_INVALID: Final = "PARAM_INVALID"
EMPTY: Final = "OP_REJECTED_EMPTY"


@dataclass(frozen=True)
class Removal:
    """The mesh without the faces, or a reason code; ``report`` holds the removed set."""

    mesh: MeshArrays | None
    reason_code: str | None
    report: dict[str, Any] = field(default_factory=dict)


def _invalid(position: int, problem: str) -> Removal:
    return Removal(None, PARAM_INVALID, {"pointer": f"/face_ids/{position}", "problem": problem})


def remove_faces(mesh: MeshArrays, face_ids: Any) -> Removal:
    """FN-KOP-01: ``mesh`` without the faces ``face_ids`` (input ids), vertices compacted."""
    ids = list(face_ids)
    m = mesh.n_faces
    if not ids:
        return Removal(None, PARAM_INVALID, {"pointer": "/face_ids", "problem": "empty"})
    for i, face in enumerate(ids):
        if isinstance(face, bool) or not isinstance(face, (int, np.integer)):
            return _invalid(i, "not an integer")
        if not 0 <= face < m:
            return _invalid(i, f"out of range 0..{m - 1}")
        if i and face <= ids[i - 1]:
            return _invalid(i, "not strictly increasing")
    removed = np.asarray(ids, dtype=np.int64)
    keep = np.ones(m, bool)
    keep[removed] = False
    if not keep.any():
        return Removal(None, EMPTY, {"n_faces": m, "n_removed": m})

    f_keep = mesh.F[keep]
    used = np.zeros(mesh.n_vertices, bool)
    used[f_keep.reshape(-1)] = True
    renumber = np.cumsum(used, dtype=np.int64) - 1
    out = MeshArrays.create(
        mesh.V[used],
        renumber[f_keep],
        frame=mesh.frame,
        face_tags=None if mesh.face_tags is None else mesh.face_tags[keep],
        vertex_attrs={name: a[used] for name, a in mesh.vertex_attrs.items()},
        display_only=mesh.display_only,
    )
    report = {
        "removed_faces": removed.tolist(),
        "n_removed": int(removed.size),
        "n_faces": out.n_faces,
        "n_vertices_removed": int(mesh.n_vertices - out.n_vertices),
    }
    return Removal(out, None, report)
