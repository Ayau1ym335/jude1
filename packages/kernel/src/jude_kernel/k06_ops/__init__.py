"""K06 ops: mesh operations (FN-KOP-*)."""

from jude_kernel.k06_ops.base_closure import Closure, close_base, triangulate_polygon
from jude_kernel.k06_ops.display_lod import (
    DisplayLod,
    decode_display_mesh,
    display_lod,
    encode_display_mesh,
)
from jude_kernel.k06_ops.guard import GuardReport, flipped_faces, guard_outcome, post_op_guard
from jude_kernel.k06_ops.normals import VertexNormals, vertex_normals
from jude_kernel.k06_ops.remove_faces import Removal, remove_faces

__all__ = [
    "Closure",
    "DisplayLod",
    "GuardReport",
    "Removal",
    "VertexNormals",
    "close_base",
    "decode_display_mesh",
    "display_lod",
    "encode_display_mesh",
    "flipped_faces",
    "guard_outcome",
    "post_op_guard",
    "remove_faces",
    "triangulate_polygon",
    "vertex_normals",
]
