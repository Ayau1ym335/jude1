"""The ``scan.cleanup.v1`` handler: replay of a scan's cleanup ops (FN-SCN-11 step 2, FN-KRP-01
stage 1; TSK-SCN-11-B; FR-020, FR-021, FR-022, FR-023, DATA-16).

The scan's recorded cleanup ops (``params.ops``, in seq order, each {seq, type, op_version,
params, enabled}) are applied to ``scan_mm`` (the single input) one after the other; the result is
``scan_prepared``. Each op runs through the kernel registry with its params validated (FN-KRP-04),
exactly as one step of the replay engine's fold: the current mesh is its single input ``mesh``,
its single output becomes the next input.

- A disabled op is skipped and leaves the mesh unchanged, so disabling an op and enabling it again
  reproduces the earlier geometry, and with every op disabled (or none) the result is ``scan_mm``
  itself: no output is produced and ``prepared_geometry_sha`` is the input's.
- The first rejected or failed op stops the replay (SAF-09): its reason code is the job's, the
  ops after it are ``not_run``, and no geometry is produced (the scan keeps its previous
  ``scan_prepared``).

Deterministic: the same inputs give the same bytes (no cache, no clock).
"""

from collections.abc import Callable, Mapping
from typing import Any, Final

from jude_kernel.core import MeshArrays, OpResult, OpStatus, decode_mesh, run
from jude_kernel.core.registry import REGISTRY
from jude_kernel.core.runner import lib_versions
from jude_kernel.k08_replay import mesh_geometry_sha256, validate_params
from jude_kernel.version import KERNEL_VERSION
from jude_worker.jobs.blob_io import INPUT_BLOBS

SCAN_CLEANUP: Final = "scan.cleanup.v1"
PREPARED_OUTPUT: Final = "scan_prepared"
OP_TYPE: Final = "scan.cleanup"


def _result(image_digest: str, status: OpStatus, report: Mapping[str, Any], *,
            outputs: Mapping[str, MeshArrays] | None = None,
            reason: str | None = None) -> OpResult:  # fmt: skip
    return OpResult(status=status, op_type=OP_TYPE, op_version=1, outputs=dict(outputs or {}),
                    report=dict(report), reason_code=reason, kernel_version=KERNEL_VERSION,
                    image_digest=image_digest, lib_versions=lib_versions())  # fmt: skip


def _summary(mesh: MeshArrays) -> dict[str, Any]:
    return {"n_vertices": mesh.n_vertices, "n_faces": mesh.n_faces,
            "geometry_sha256": mesh_geometry_sha256(mesh)}  # fmt: skip


def replay_cleanup(
    mesh: MeshArrays, ops: list[Mapping[str, Any]], image_digest: str
) -> tuple[MeshArrays, list[dict[str, Any]], str | None, OpStatus]:
    """(last valid mesh, per-op steps, reason code of the stopping op, status)."""
    steps: list[dict[str, Any]] = []
    stop: tuple[str | None, OpStatus] | None = None
    for op in ops:
        step = {"seq": op["seq"], "type": op["type"], "op_version": op["op_version"]}
        if stop is not None:
            steps.append({**step, "status": "not_run"})
            continue
        if not op["enabled"]:
            steps.append({**step, "status": "skipped"})
            continue
        out = run(REGISTRY, op["type"], op["op_version"], {"mesh": mesh}, op["params"],
                  validate=validate_params, image_digest=image_digest)  # fmt: skip
        if out.status is not OpStatus.OK:
            status = "rejected" if out.status is OpStatus.REJECTED else "failed"
            steps.append({**step, "status": status, "reason_code": out.reason_code,
                          "report": dict(out.report)})  # fmt: skip
            stop = (out.reason_code, out.status)
            continue
        mesh = out.outputs["mesh"]
        steps.append({**step, "status": "ok", **_summary(mesh)})
    if stop is not None:
        return mesh, steps, stop[0], stop[1]
    return mesh, steps, None, OpStatus.OK


def cleanup_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``scan.cleanup.v1`` handler (FN-SCN-11)."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        ops = params.get("ops")
        if not isinstance(ops, list) or not all(isinstance(o, Mapping) for o in ops):
            return _result(image_digest, OpStatus.REJECTED, {}, reason="PARAM_INVALID")
        (sha,) = payload["inputs"]
        scan_mm = decode_mesh(payload[INPUT_BLOBS][sha])
        mesh, steps, reason, status = replay_cleanup(scan_mm, ops, image_digest)
        report: dict[str, Any] = {
            "source_sha256": sha,
            "steps": steps,
            "input_geometry_sha256": mesh_geometry_sha256(scan_mm),
        }
        if status is not OpStatus.OK:
            return _result(image_digest, status, report, reason=reason)
        ran = any(s["status"] == "ok" for s in steps)
        report |= {"prepared": _summary(mesh)}
        return _result(image_digest, OpStatus.OK, report,
                       outputs={PREPARED_OUTPUT: mesh} if ran else None)  # fmt: skip

    return handle
