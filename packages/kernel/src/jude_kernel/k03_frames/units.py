"""FN-KFR-01 Scale to millimetres (ALG-30; FR-012). Recorded as the op ``units.to_mm`` v1.

The file's unit is converted to mm exactly once, as the first step of scan preparation (stage
1 of the replay, FN-KRP-01):

    V_mm = s · V,   s = 1 (mm), 10 (cm), 1000 (m), 25.4 (inch)

- **Exactness.** The result is exactly numpy's elementwise product with s, so it is bitwise
  reproducible. Multiplying by 10, 1000 or 25.4 is not exact in binary: each coordinate
  carries at most 0.5 ulp of rounding (ALG-30 §5), far inside DEC-025.
- **What does not change.** Faces, face tags and vertex attributes are unchanged. Angles and
  topology are therefore unchanged too.
- **Frame.** F_scan is F_file scaled, with the same axes.
- **No defaults.** The factors are the definitions of the units; they are not a choice. The
  unit itself is the technician's confirmation and has no default: a missing ``unit`` is
  PARAM_NOT_SET, an unknown one PARAM_INVALID (FN-KRP-04). The domain refuses an
  unconfirmed unit earlier, with UNIT_NOT_CONFIRMED.

The op follows the replay contract (input ``mesh`` → output ``mesh``) and is registered in the
shipped registry (``jude_kernel.core.registry.REGISTRY``).
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import Frame, MeshArrays
from jude_kernel.core.registry import OpSpec
from jude_kernel.core.result import OpOutcome

UNITS_TO_MM: Final = "units.to_mm"
UNIT_FACTORS: Final[Mapping[str, float]] = MappingProxyType(
    {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4}
)

PARAMS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["unit"],
    "properties": {"unit": {"enum": list(UNIT_FACTORS)}},
}


def scale_to_mm(V: Any, unit: str) -> NDArray[np.float64]:  # noqa: N803 - DS-01
    """V · s for the confirmed ``unit`` (exactly numpy's product, so bitwise reproducible)."""
    if unit not in UNIT_FACTORS:
        raise KernelContractError(f"unit: one of {list(UNIT_FACTORS)} required, got {unit!r}")
    out: NDArray[np.float64] = np.asarray(V, dtype=np.float64) * UNIT_FACTORS[unit]
    return out


def units_to_mm(inputs: Mapping[str, MeshArrays], params: Mapping[str, Any]) -> OpOutcome:
    """The registered op: the F_file mesh in mm, as F_scan."""
    mesh = inputs["mesh"]
    if mesh.frame is not Frame.F_FILE:
        raise KernelContractError(f"units.to_mm takes the F_file mesh, got {mesh.frame}")
    unit = params["unit"]
    out = MeshArrays.create(
        scale_to_mm(mesh.V, unit),
        mesh.F,
        frame=Frame.F_SCAN,
        face_tags=mesh.face_tags,
        vertex_attrs=dict(mesh.vertex_attrs),
    )
    return OpOutcome.ok({"mesh": out}, {"unit": unit, "factor": UNIT_FACTORS[unit]})


UNITS_TO_MM_V1: Final = OpSpec(
    type=UNITS_TO_MM,
    version=1,
    fn=units_to_mm,
    params_schema=PARAMS_SCHEMA,
    input_kinds=("mesh",),
    output_kinds=("mesh",),
    topology_preserving=True,
    guard=False,
    idempotent=False,  # applying it twice scales twice
    description="FN-KFR-01: file units to mm (ALG-30)",
)
