"""FN-UIX-05 Region selection tools, the ``uix.select.v1`` job (TSK-UIX-05-B; FR-020, FR-050,
FR-179; ALG-43 (a)).

Resolves a viewer selection against the **full-resolution** mesh it was made on (the viewer
draws a display LOD; the stored truth is the full mesh):

- ``mode: "polygon"``: a lasso or brush stroke as a polygon in normalised device coordinates
  plus the camera's 4x4 view-projection matrix (row-major): the faces whose centroids project
  inside or onto the polygon (``select_in_polygon``, exact predicates);
- ``mode: "component"``: the connected component of one picked face (``component_faces``).

Input: one jude-arr/1 mesh (the artifact the selection is made on). Output: no stored
artifact; the report carries ``face_ids`` (ascending), their count and the mesh's face count,
for the preview and for the op that the technician then adds (FN-SCN-11, FN-DES). An empty
selection is a valid result (FS: no op is added). Malformed parameters are rejected with
PARAM_INVALID (missing: PARAM_NOT_SET); nothing is defaulted.
"""

from collections.abc import Callable, Mapping
from typing import Any, Final

from jude_kernel.core import OpResult, OpStatus, decode_mesh
from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.runner import lib_versions
from jude_kernel.k04_anchors.selection import component_faces, select_in_polygon
from jude_kernel.version import KERNEL_VERSION
from jude_worker.jobs.blob_io import INPUT_BLOBS

UIX_SELECT: Final = "uix.select.v1"
OP_TYPE: Final = "uix.select"
REQUIRED: Final = {"polygon": ("polygon", "view_projection"), "component": ("face_id",)}


def _result(image_digest: str, status: OpStatus, *, report: Mapping[str, Any] | None = None,
            reason: str | None = None) -> OpResult:  # fmt: skip
    return OpResult(status=status, op_type=OP_TYPE, op_version=1, outputs={},
                    report=dict(report or {}), reason_code=reason, kernel_version=KERNEL_VERSION,
                    image_digest=image_digest, lib_versions=lib_versions())  # fmt: skip


def select_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``uix.select.v1`` handler, stamping results with ``image_digest``."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        mode = params.get("mode")
        if mode is None:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_NOT_SET")
        if mode not in REQUIRED:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID")
        if any(k not in params for k in REQUIRED[mode]):
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_NOT_SET")
        (sha,) = payload["inputs"]
        mesh = decode_mesh(payload[INPUT_BLOBS][sha])
        try:
            if mode == "polygon":
                faces = select_in_polygon(mesh.V, mesh.F, params["view_projection"],
                                          params["polygon"])  # fmt: skip
            else:
                faces = component_faces(mesh.V, mesh.F, params["face_id"])
        except (KernelContractError, ValueError, TypeError):
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID")
        report = {"mode": mode, "mesh_sha256": sha, "mesh_faces": mesh.n_faces,
                  "selected": int(faces.shape[0]),
                  "face_ids": [int(f) for f in faces]}  # fmt: skip
        return _result(image_digest, OpStatus.OK, report=report)

    return handle
