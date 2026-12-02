"""FN-KVL-07 Solid validity check, ``validate.solid`` (ALG-13; FR-080, FR-081, FR-082).

Decides whether a mesh (the generated positive) is a valid closed solid. It is a conjunction of
the K02 checks, each reported separately and labelled "геометрическая проверка" (a geometric
check, FR-082). A pass says nothing clinical: it is geometry only.

**Checks**, evaluated in this fixed order (FS FN-KVL-07):

| id | name | passes when | from |
|---|---|---|---|
| C1 | boundary_edges | 0 boundary edges | FN-KVL-01 |
| C2 | non_manifold | 0 non-manifold edges and 0 non-manifold vertices | FN-KVL-01 |
| C3 | self_intersections | 0 intersecting pairs | FN-KVL-05 |
| C4 | components | exactly 1 edge-connected component | FN-KVL-03 |
| C5 | orientation | 0 inconsistent edges and outward volume | FN-KVL-04, FN-KVL-06 |
| D1 | degenerate_faces | 0 degenerate faces; **reported, not blocking** | FN-KVL-02 |

``passed`` = C1 ∧ C2 ∧ C3 ∧ C4 ∧ C5. D1 is reported but does not decide, as FN-KVL-07 step 2
says. (ALG-13's summary lists degenerate faces among the conjunction; the function
specification, which is more specific, makes it non-blocking.)

**C5 on each component.** A closed component must enclose a positive signed volume (V > 0,
outward, FN-KVL-04). A component that is not closed has no volume; its outward hint must not
say inward. So a hole fails C1 only, and an inward or inconsistently wound mesh fails C5 only.
The reported value is the whole mesh's signed volume (FN-KVL-06) when it is watertight, else
null.

**C3 work budget.** ``max_pairs`` is the deployment's cap on candidate pairs (FN-KVL-05), with
no default. Over the cap, C3 is not computed: its value is null, its reason is
SELF_INTERSECTION_TIMEOUT, and it does not pass, so the mesh is never called valid unchecked.

Every check is exact or combinatorial: there is no tolerance in this function.

**Output** (DS-25 validity/1): ``{schema, geometry_sha, kernel_version, passed, checks: [{id,
name, label_ru, value, passed, blocking, reason_code}]}``, bound to the geometry hash of the
input (``k08_replay.geometry_hash``). The registered op ``validate.solid`` v1 (``jude_kernel.ops``)
returns it as the report of an OpResult with no output geometry.
"""

from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k02_validate.closure import closure_metrics
from jude_kernel.k02_validate.components import connected_components
from jude_kernel.k02_validate.degenerate import degenerate_faces
from jude_kernel.k02_validate.self_intersection import self_intersections
from jude_kernel.k02_validate.topology import edge_topology
from jude_kernel.k02_validate.winding import orientation
from jude_kernel.k08_replay.geometry_hash import geometry_sha256
from jude_kernel.version import KERNEL_VERSION

SCHEMA: Final = "validity/1"
LABEL_RU: Final = "геометрическая проверка"  # FR-082: a geometric check, nothing more


@dataclass(frozen=True)
class SolidCheck:
    id: str
    name: str
    value: int | float | None  # None: not computed (C3 over budget) or undefined (open volume)
    passed: bool
    blocking: bool = True
    reason_code: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "label_ru": LABEL_RU, "value": self.value,
                "passed": self.passed, "blocking": self.blocking,
                "reason_code": self.reason_code}  # fmt: skip


@dataclass(frozen=True)
class ValidityReport:
    geometry_sha: str
    checks: tuple[SolidCheck, ...]
    kernel_version: str = KERNEL_VERSION

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks if c.blocking)

    def check(self, check_id: str) -> SolidCheck:
        return next(c for c in self.checks if c.id == check_id)

    @property
    def failed(self) -> tuple[str, ...]:
        """Ids of the blocking checks that did not pass, in check order."""
        return tuple(c.id for c in self.checks if c.blocking and not c.passed)

    def as_json(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "geometry_sha": self.geometry_sha,
                "kernel_version": self.kernel_version, "passed": self.passed,
                "checks": [c.as_json() for c in self.checks]}  # fmt: skip


def validate_solid(V: Any, F: Any, *, max_pairs: int) -> ValidityReport:  # noqa: N803 - DS-01
    """FN-KVL-07: the C1…C5 solid checks and the D1 report of (V, F)."""
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
        raise KernelContractError("max_pairs: the configured work budget is required (no default)")
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    topo = edge_topology(v, f)  # validates F
    f = f.astype(np.int64)
    inter = self_intersections(v, f, max_pairs=max_pairs)
    comps = connected_components(v, f)
    orient = orientation(v, f)
    volume = closure_metrics(v, f).volume_mm3
    degenerate = degenerate_faces(v, f)

    outward = all(c.outward is True if c.closed else c.outward is not False
                  for c in orient.components)  # fmt: skip
    n_degenerate = int(degenerate.repeated_index.size + degenerate.collinear.size)
    non_manifold = topo.non_manifold_edges + topo.non_manifold_vertices
    checks = (
        SolidCheck("C1", "boundary_edges", topo.boundary_edges, topo.boundary_edges == 0),
        SolidCheck("C2", "non_manifold", non_manifold, non_manifold == 0),
        SolidCheck(
            "C3", "self_intersections", inter.count, inter.count == 0, reason_code=inter.reason_code
        ),
        SolidCheck("C4", "components", comps.components, comps.components == 1),
        SolidCheck(
            "C5",
            "orientation",
            volume,
            f.shape[0] > 0 and orient.inconsistent_edges == 0 and outward,
        ),
        SolidCheck("D1", "degenerate_faces", n_degenerate, n_degenerate == 0, blocking=False),
    )
    return ValidityReport(geometry_sha256(v, f.astype(np.int32)), checks)  # DS-01: F int32
