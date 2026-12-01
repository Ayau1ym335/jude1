"""FN-KVL-03 Connected components (ALG-09; FR-013, FR-080).

Counts the separate pieces of a mesh (fragments, hair, a cap, background) for the cleanup UI.

1. **Graph.** Faces are nodes. Two faces are joined when they share an undirected edge,
   manifold or not (ALG-09). Faces that touch only at a vertex stay apart: a bow-tie is two
   components. A face with a repeated vertex index still joins through its real edge.
2. **Union-find** (numba) over consecutive equal edge keys after one sort.
3. **Order and labels.** Components are ordered by (-face count, smallest face id), and that
   order is the label: component 0 is the largest. The order is deterministic and independent
   of the order of the input faces, apart from this rule.
4. **Per component:** face count, area (Σ ½‖(b - a) x (c - a)‖, by ``math.fsum``) and the
   axis-aligned bounding box of its vertices.

Every face belongs to exactly one component, so the face counts sum to m.
"""

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k02_validate.topology import _find, _roots
from jude_kernel.shared.jit import kernel_jit


@dataclass(frozen=True)
class Component:
    id: int
    faces: int
    area_mm2: float
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    first_face: int

    def as_json(self) -> dict[str, Any]:
        return {"id": self.id, "faces": self.faces, "area_mm2": self.area_mm2,
                "bbox": [list(self.bbox_min), list(self.bbox_max)]}  # fmt: skip


@dataclass(frozen=True)
class ComponentsReport:
    labels: NDArray[np.int64]  # component id of every face
    items: tuple[Component, ...]

    @property
    def components(self) -> int:
        return len(self.items)

    def as_json(self) -> dict[str, Any]:
        return {"components": self.components, "items": [c.as_json() for c in self.items]}


@kernel_jit
def _join_runs(order: Any, keys: Any, face: Any, parent: Any) -> None:
    n = order.shape[0]
    i = 0
    while i < n:
        j = i + 1
        while j < n and keys[order[j]] == keys[order[i]]:
            ra, rb = _find(parent, face[order[i]]), _find(parent, face[order[j]])
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
            j += 1
        i = j


def connected_components(V: Any, F: Any) -> ComponentsReport:  # noqa: N803 - DS-01
    """FN-KVL-03: the edge-connected face components of (V, F), largest first."""
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError("V (n, 3) and F (m, 3) required")
    if f.size and (f.dtype.kind not in "iu" or int(f.min()) < 0 or int(f.max()) >= v.shape[0]):
        raise KernelContractError("F: integer indices within 0..n-1 required")
    f = f.astype(np.int64)
    m, n = f.shape[0], max(v.shape[0], 1)
    if m == 0:
        return ComponentsReport(np.zeros(0, np.int64), ())
    a, b = f.reshape(-1), np.roll(f, -1, axis=1).reshape(-1)
    keep = a != b  # a repeated index gives a self-loop, not an edge
    keys = (np.minimum(a, b) * n + np.maximum(a, b))[keep]
    face = np.repeat(np.arange(m, dtype=np.int64), 3)[keep]
    parent = np.arange(m, dtype=np.int64)
    _join_runs(np.argsort(keys, kind="stable"), keys, face, parent)
    root = np.empty(m, dtype=np.int64)
    _roots(parent, root)  # root = the smallest face id of each component
    roots, counts = np.unique(root, return_counts=True)
    order = np.lexsort((roots, -counts))  # (-face count, smallest face id)
    label_of_root = np.empty(m, dtype=np.int64)
    label_of_root[roots[order]] = np.arange(roots.size)
    labels = label_of_root[root]
    corners = v[f]
    areas = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0],
                                    corners[:, 2] - corners[:, 0]), axis=1) / 2.0  # fmt: skip
    items = []
    for k, r in enumerate(roots[order].tolist()):
        ids = np.flatnonzero(labels == k)
        pts = corners[ids].reshape(-1, 3)
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        items.append(Component(k, int(ids.size), math.fsum(float(x) for x in areas[ids]),
                               (float(lo[0]), float(lo[1]), float(lo[2])),
                               (float(hi[0]), float(hi[1]), float(hi[2])), int(r)))  # fmt: skip
    labels.setflags(write=False)
    return ComponentsReport(labels, tuple(items))


def warm_up() -> None:
    """Compile (or load from cache) the union-find kernel (X-06 §6.4)."""
    connected_components(np.eye(3), np.array([[0, 1, 2]], np.int32))
