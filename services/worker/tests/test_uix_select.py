"""UT-FN-UIX-05 (worker half): the ``uix.select.v1`` handler (TSK-UIX-05-B; ALG-43 (a)).

The face sets themselves are checked against a brute-force projection in
packages/kernel/tests/test_k04_selection.py; here: the job's parameters and report.
"""

import hashlib
from typing import Any

import numpy as np
import pytest

from jude_kernel.core import Frame, MeshArrays, OpStatus
from jude_kernel.core.jarr import encode_mesh
from jude_kernel.k04_anchors.selection import component_faces, select_in_polygon
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.uix import UIX_SELECT, select_handler

DIGEST = "sha256:" + "e" * 64
EYE = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
SQUARE = [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]]


def mesh() -> MeshArrays:
    """Two planar grids: 4x4 cells in z = 0 and 2x2 cells in z = 1 (two components)."""

    def grid(n: int, z: float, offset: int) -> tuple[list[Any], list[Any]]:
        t = np.linspace(-1.0, 1.0, n + 1)
        verts = [(float(x), float(y), z) for x in t for y in t]
        faces = []
        for i in range(n):
            for j in range(n):
                a, b = offset + i * (n + 1) + j, offset + (i + 1) * (n + 1) + j
                faces += [(a, b, b + 1), (a, b + 1, a + 1)]
        return verts, faces

    v1, f1 = grid(4, 0.0, 0)
    v2, f2 = grid(2, 1.0, len(v1))
    return MeshArrays.create(np.array(v1 + v2), np.array(f1 + f2), frame=Frame.F_SCAN)


def run(params: dict[str, Any]) -> Any:
    blob = encode_mesh(mesh())
    sha = hashlib.sha256(blob).hexdigest()
    return select_handler(DIGEST)(
        {"inputs": [sha], INPUT_BLOBS: {sha: blob}, "params": params}
    ), sha


def test_polygon_mode_reports_the_full_resolution_face_ids() -> None:
    r, sha = run({"mode": "polygon", "polygon": SQUARE, "view_projection": EYE})
    m = mesh()
    expected = select_in_polygon(m.V, m.F, np.array(EYE), SQUARE).tolist()
    assert r.status is OpStatus.OK and r.outputs == {}
    assert r.report == {"mode": "polygon", "mesh_sha256": sha, "mesh_faces": 40,
                        "selected": len(expected), "face_ids": expected}  # fmt: skip
    assert 0 < len(expected) < 40 and r.op_type == "uix.select" and r.image_digest == DIGEST


def test_component_mode_reports_the_whole_component() -> None:
    r, _ = run({"mode": "component", "face_id": 35})
    assert r.report["face_ids"] == list(range(32, 40)) == component_faces(
        mesh().V, mesh().F, 35).tolist()  # fmt: skip


def test_an_empty_selection_is_ok() -> None:
    r, _ = run({"mode": "polygon", "polygon": [[0.9, 0.9], [0.95, 0.9], [0.95, 0.95]],
                "view_projection": EYE})  # fmt: skip
    assert (r.status, r.report["selected"], r.report["face_ids"]) == (OpStatus.OK, 0, [])


@pytest.mark.parametrize(
    ("params", "code"),
    [({}, "PARAM_NOT_SET"), ({"mode": "lasso"}, "PARAM_INVALID"),
     ({"mode": "polygon", "polygon": SQUARE}, "PARAM_NOT_SET"),
     ({"mode": "component"}, "PARAM_NOT_SET"),
     ({"mode": "component", "face_id": 40}, "PARAM_INVALID"),
     ({"mode": "component", "face_id": True}, "PARAM_INVALID"),
     ({"mode": "component", "face_id": "3"}, "PARAM_INVALID"),
     ({"mode": "polygon", "polygon": SQUARE[:2], "view_projection": EYE}, "PARAM_INVALID"),
     ({"mode": "polygon", "polygon": [[2, 0], [0, 1], [0, 0]], "view_projection": EYE},
      "PARAM_INVALID"),
     ({"mode": "polygon", "polygon": SQUARE, "view_projection": EYE[:3]}, "PARAM_INVALID"),
     ({"mode": "polygon", "polygon": "x", "view_projection": EYE}, "PARAM_INVALID")],
)  # fmt: skip
def test_parameters_are_never_defaulted(params: dict[str, Any], code: str) -> None:
    r, _ = run(params)
    assert (r.status, r.reason_code) == (OpStatus.REJECTED, code)


def test_registered() -> None:
    assert UIX_SELECT in make_handlers(DIGEST)
