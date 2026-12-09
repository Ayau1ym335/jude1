"""The registered op ``cleanup.fill_holes`` v1 (FN-KOP-02, DS-03); the geometry is in
``k06_ops.hole_fill`` and is loaded when the op runs (see ``jude_kernel.ops``).

Every parameter is required and none has a default (IDR-25): the loops are the technician's
selection on this op's input; the perimeter limit P and the loop-size cap n_max are
configuration values (n_max from BM-02 hole statistics, TQ-12); ``max_pairs`` is the
deployment's self-intersection work budget for the guard (FN-KOP-13).
"""

from collections.abc import Mapping
from typing import Any, Final

from jude_kernel.core.mesh import MeshArrays
from jude_kernel.core.registry import OpSpec
from jude_kernel.core.result import OpOutcome

CLEANUP_FILL_HOLES: Final = "cleanup.fill_holes"
PARAMS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["loop_ids", "max_perimeter_mm", "max_loop_vertices", "refine", "fair",
                 "max_pairs"],
    "properties": {
        "loop_ids": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 1,
                     "uniqueItems": True},
        "max_perimeter_mm": {"type": "number", "exclusiveMinimum": 0},
        "max_loop_vertices": {"type": "integer", "minimum": 3},
        "refine": {"type": "boolean"},
        "fair": {"type": "boolean"},
        "max_pairs": {"type": "integer", "minimum": 1},
    },
}  # fmt: skip


def cleanup_fill_holes(inputs: Mapping[str, MeshArrays], params: Mapping[str, Any]) -> OpOutcome:
    """The mesh with the selected holes closed (output ``mesh``), or the FN-KOP-02 rejection."""
    from jude_kernel.k06_ops.hole_fill import fill_holes

    out = fill_holes(inputs["mesh"], **{k: params[k] for k in PARAMS_SCHEMA["required"]})
    if out.mesh is None:
        assert out.reason_code is not None  # noqa: S101 - HoleFill contract
        return OpOutcome.rejected(out.reason_code, out.report)
    return OpOutcome.ok({"mesh": out.mesh}, out.report)


CLEANUP_FILL_HOLES_V1: Final = OpSpec(
    type=CLEANUP_FILL_HOLES,
    version=1,
    fn=cleanup_fill_holes,
    params_schema=PARAMS_SCHEMA,
    input_kinds=("mesh",),
    output_kinds=("mesh",),
    topology_preserving=False,
    guard=False,  # the guard runs inside the op, on the appended patch
    idempotent=False,  # the loop ids name loops of the input; filled loops are gone after
    description="FN-KOP-02: fill selected holes up to a perimeter limit (ALG-16)",
)
