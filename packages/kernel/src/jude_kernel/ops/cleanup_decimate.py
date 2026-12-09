"""The registered op ``cleanup.decimate`` v1 (FN-KOP-03, DS-03; IDR-25); the geometry is in
``k06_ops.decimate`` and is loaded when the op runs (see ``jude_kernel.ops``).

The one parameter, ``target_faces``, is the face count to reach (a positive integer, never
defaulted). The domain enables the op only when a scan exceeds the face cap N (IDR-25) and
passes N or the technician's value. A result above the target by more than 1 % is still the
op's output, with the warning TARGET_NOT_REACHED in its report.
"""

from collections.abc import Mapping
from typing import Any, Final

from jude_kernel.core.mesh import MeshArrays
from jude_kernel.core.registry import OpSpec
from jude_kernel.core.result import OpOutcome

CLEANUP_DECIMATE: Final = "cleanup.decimate"

PARAMS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["target_faces"],
    "properties": {"target_faces": {"type": "integer", "minimum": 1}},
}


def cleanup_decimate(inputs: Mapping[str, MeshArrays], params: Mapping[str, Any]) -> OpOutcome:
    """The decimated mesh (output ``mesh``) and its report, or VALIDITY_FAILED."""
    from jude_kernel.k06_ops.decimate import decimate

    out = decimate(inputs["mesh"], target_faces=params["target_faces"])
    if out.mesh is None:
        assert out.reason_code is not None  # noqa: S101 - Decimation contract
        return OpOutcome.failed(out.reason_code, out.report)
    return OpOutcome.ok({"mesh": out.mesh}, out.report)


CLEANUP_DECIMATE_V1: Final = OpSpec(
    type=CLEANUP_DECIMATE,
    version=1,
    fn=cleanup_decimate,
    params_schema=PARAMS_SCHEMA,
    input_kinds=("mesh",),
    output_kinds=("mesh",),
    topology_preserving=False,
    guard=False,  # flips are refused per collapse (exact orient3d) and the manifold check runs
    idempotent=False,  # a second run on the output decimates further when the target is lower
    description="FN-KOP-03: quadric-error edge collapse to a target face count (ALG-17)",
)
