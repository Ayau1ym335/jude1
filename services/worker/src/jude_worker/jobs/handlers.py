"""Registered job handlers: job type (e.g. ``regenerate.v1``) -> handler (FN-JOB-02 step 3).

Each handler takes the job payload (DS-17, job/1, plus ``input_blobs`` loaded by the worker:
``blob_io``) and returns the kernel's OpResult. Handlers arrive with the tasks that own each job
type (FN-SCN, FN-DES, FN-EXP ...); a job whose type has no handler fails with JOB_TYPE_UNKNOWN.

``display.lod.v1`` (FN-KOP-04 for the viewer, FN-UIX-02; TSK-UIX-02-B):

- inputs: exactly one jude-arr/1 mesh (the source artifact);
- params: ``target_faces``, the deployment's display budget (PM-10). It is never defaulted:
  missing -> rejected PARAM_NOT_SET, not a positive integer -> rejected PARAM_INVALID;
- an empty source (no faces) -> rejected OP_REJECTED_EMPTY (ALG-56);
- output ``display_lod``: the display_only copy, stored as jude-mesh/1 by the worker;
- report: source and output face counts, whether it was decimated, and the budget used.

The image digest is stamped on every result (IF-03); the worker passes it in from its
deployment (``JUDE_IMAGE_DIGEST``), because a container cannot know its own digest.
"""

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, Final

import fast_simplification

from jude_kernel.core import MeshArrays, OpResult, OpStatus, decode_mesh
from jude_kernel.core.runner import lib_versions
from jude_kernel.k06_ops.display_lod import display_lod
from jude_kernel.version import KERNEL_VERSION
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.executor import Handler

DISPLAY_LOD: Final = "display.lod.v1"
DISPLAY_LOD_OP: Final = "display.lod"
DISPLAY_LOD_OUTPUT: Final = "display_lod"


def _result(
    image_digest: str,
    status: OpStatus,
    *,
    outputs: Mapping[str, MeshArrays] | None = None,
    report: Mapping[str, Any] | None = None,
    reason: str | None = None,
) -> OpResult:
    return OpResult(
        status=status,
        op_type=DISPLAY_LOD_OP,
        op_version=1,
        outputs=dict(outputs or {}),
        report=dict(report or {}),
        reason_code=reason,
        kernel_version=KERNEL_VERSION,
        image_digest=image_digest,
        lib_versions={**lib_versions(), "fast-simplification": fast_simplification.__version__},
    )


def display_lod_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``display.lod.v1`` handler, stamping results with ``image_digest``."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        if "target_faces" not in params:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_NOT_SET")
        target = params["target_faces"]
        if isinstance(target, bool) or not isinstance(target, int) or target < 1:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID")
        (sha,) = payload["inputs"]
        mesh = decode_mesh(payload[INPUT_BLOBS][sha])
        if mesh.n_faces == 0:
            return _result(image_digest, OpStatus.REJECTED, reason="OP_REJECTED_EMPTY")
        lod = display_lod(mesh, target_faces=target)
        report = {
            "source_sha256": sha,
            "source_faces": lod.source_faces,
            "faces": lod.mesh.n_faces,
            "vertices": lod.mesh.n_vertices,
            "decimated": lod.decimated,
            "target_faces": target,
            "frame": lod.mesh.frame.value,
        }
        return _result(image_digest, OpStatus.OK, outputs={DISPLAY_LOD_OUTPUT: lod.mesh},
                       report=report)  # fmt: skip

    return handle


def make_handlers(image_digest: str, *, test_only_jobs: bool = False) -> Mapping[str, Handler]:
    """Every registered job type's handler. The walking-skeleton jobs (XC-WSK-01) are registered
    only in a test environment (``test_only_jobs``; FN-CFG-07, IDR-31)."""
    from jude_worker.jobs.cleanup import SCAN_CLEANUP, cleanup_handler
    from jude_worker.jobs.scn import (
        SCAN_GATE,
        SCAN_INTEGRITY,
        SCAN_PARSE,
        SCAN_SIZE_CHECK,
        SCAN_TO_MM,
        gate_handler,
        integrity_handler,
        parse_handler,
        size_check_handler,
        to_mm_handler,
    )
    from jude_worker.jobs.uix import UIX_SELECT, select_handler

    handlers: dict[str, Handler] = {
        DISPLAY_LOD: display_lod_handler(image_digest),
        SCAN_PARSE: parse_handler(image_digest),  # FN-SCN-02
        SCAN_TO_MM: to_mm_handler(image_digest),  # FN-SCN-04
        SCAN_INTEGRITY: integrity_handler(image_digest),  # FN-SCN-05
        SCAN_GATE: gate_handler(image_digest),  # FN-SCN-06
        SCAN_SIZE_CHECK: size_check_handler(image_digest),  # FN-SCN-08
        SCAN_CLEANUP: cleanup_handler(image_digest),  # FN-SCN-11
        UIX_SELECT: select_handler(image_digest),  # FN-UIX-05
    }
    if test_only_jobs:
        from jude_worker.jobs.wsk import WSK_EXPORT, WSK_PREPARE, export_handler, prepare_handler

        handlers[WSK_PREPARE] = prepare_handler(image_digest)
        handlers[WSK_EXPORT] = export_handler(image_digest)
    return MappingProxyType(handlers)
