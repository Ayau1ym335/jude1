"""The registered op ``validate.solid`` v1 (FN-KVL-07, DS-03); the checks are in
``k02_validate.solid`` and are loaded when the op runs (see ``jude_kernel.ops``)."""

from collections.abc import Mapping
from typing import Any, Final

from jude_kernel.core.mesh import MeshArrays
from jude_kernel.core.registry import OpSpec
from jude_kernel.core.result import OpOutcome

VALIDATE_SOLID: Final = "validate.solid"
PARAMS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["max_pairs"],
    "properties": {"max_pairs": {"type": "integer", "minimum": 1}},
}


def validate_solid_op(inputs: Mapping[str, MeshArrays], params: Mapping[str, Any]) -> OpOutcome:
    """The validity report (DS-25) of the input mesh; no output geometry."""
    from jude_kernel.k02_validate.solid import validate_solid

    mesh = inputs["mesh"]
    return OpOutcome.ok({}, validate_solid(mesh.V, mesh.F, max_pairs=params["max_pairs"]).as_json())


VALIDATE_SOLID_V1: Final = OpSpec(
    type=VALIDATE_SOLID,
    version=1,
    fn=validate_solid_op,
    params_schema=PARAMS_SCHEMA,
    input_kinds=("mesh",),
    output_kinds=(),
    topology_preserving=True,
    guard=False,
    idempotent=True,
    description="FN-KVL-07: composite solid validity (ALG-13)",
)
