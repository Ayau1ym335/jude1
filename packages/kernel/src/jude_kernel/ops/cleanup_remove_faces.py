"""The registered op ``cleanup.remove_faces`` v1 (FN-KOP-01, DS-03); the geometry is in
``k06_ops.remove_faces`` and is loaded when the op runs (see ``jude_kernel.ops``).

The one parameter, ``face_ids``, is the technician's selection on this op's input mesh: a
non-empty array of distinct non-negative integers. Order (strictly increasing) and range
(< m, known only with the mesh) are checked by the op itself, also as PARAM_INVALID.
"""

from collections.abc import Mapping
from typing import Any, Final

from jude_kernel.core.mesh import MeshArrays
from jude_kernel.core.registry import OpSpec
from jude_kernel.core.result import OpOutcome

CLEANUP_REMOVE_FACES: Final = "cleanup.remove_faces"
PARAMS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["face_ids"],
    "properties": {
        "face_ids": {
            "type": "array",
            "items": {"type": "integer", "minimum": 0},
            "minItems": 1,
            "uniqueItems": True,
        },
    },
}


def cleanup_remove_faces(inputs: Mapping[str, MeshArrays], params: Mapping[str, Any]) -> OpOutcome:
    """The mesh without the selected faces (output ``mesh``), or the FN-KOP-01 rejection."""
    from jude_kernel.k06_ops.remove_faces import remove_faces

    out = remove_faces(inputs["mesh"], params["face_ids"])
    if out.mesh is None:
        assert out.reason_code is not None  # noqa: S101 - Removal contract
        return OpOutcome.rejected(out.reason_code, out.report)
    return OpOutcome.ok({"mesh": out.mesh}, out.report)


CLEANUP_REMOVE_FACES_V1: Final = OpSpec(
    type=CLEANUP_REMOVE_FACES,
    version=1,
    fn=cleanup_remove_faces,
    params_schema=PARAMS_SCHEMA,
    input_kinds=("mesh",),
    output_kinds=("mesh",),
    topology_preserving=False,
    guard=False,  # nothing moves: no flip or new intersection is possible
    idempotent=False,  # the ids name faces of the input; the output has other ids
    description="FN-KOP-01: remove selected faces and compact vertices (ALG-15)",
)
