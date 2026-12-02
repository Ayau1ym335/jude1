"""The registered op ``positive.close_base`` v1 (FN-KOP-06, DS-03); the geometry is in
``k06_ops.base_closure`` and is loaded when the op runs (see ``jude_kernel.ops``).

Every parameter is required and none has a default: the base plane and extension are clinic
values (DEC-029, ``positive_base``), and ``max_pairs`` is the deployment's self-intersection
work budget for the final solid check (FN-KVL-05/07). IDR-01: the domain pins this op as the
last op of every design.
"""

from collections.abc import Mapping
from typing import Any, Final

from jude_kernel.core.mesh import MeshArrays
from jude_kernel.core.registry import OpSpec
from jude_kernel.core.result import OpOutcome

POSITIVE_CLOSE_BASE: Final = "positive.close_base"
VEC3: Final[dict[str, Any]] = {"type": "array", "items": {"type": "number"}, "minItems": 3,
                               "maxItems": 3}  # fmt: skip
PARAMS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["base_point", "base_normal", "extension_mm", "max_pairs"],
    "properties": {
        "base_point": VEC3,
        "base_normal": VEC3,
        "extension_mm": {"type": "number", "minimum": 0},
        "max_pairs": {"type": "integer", "minimum": 1},
    },
}


def positive_close_base(inputs: Mapping[str, MeshArrays], params: Mapping[str, Any]) -> OpOutcome:
    """The closed positive (output ``mesh``), or the FN-KOP-06 rejection."""
    from jude_kernel.k06_ops.base_closure import close_base

    out = close_base(inputs["mesh"], base_point=params["base_point"],
                     base_normal=params["base_normal"], extension_mm=params["extension_mm"],
                     max_pairs=params["max_pairs"])  # fmt: skip
    if out.mesh is None:
        assert out.reason_code is not None  # noqa: S101 - Closure contract
        return OpOutcome.rejected(out.reason_code, out.report)
    return OpOutcome.ok({"mesh": out.mesh}, out.report)


POSITIVE_CLOSE_BASE_V1: Final = OpSpec(
    type=POSITIVE_CLOSE_BASE,
    version=1,
    fn=positive_close_base,
    params_schema=PARAMS_SCHEMA,
    input_kinds=("mesh",),
    output_kinds=("mesh",),
    topology_preserving=False,
    guard=False,  # validated by FN-KVL-07 inside the op
    idempotent=False,  # a second cut would remove the base cap
    description="FN-KOP-06: positive closure and base (ALG-24)",
)
