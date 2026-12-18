"""UT-FN-SCN-11 (worker): the ``scan.cleanup.v1`` replay of recorded cleanup ops (TSK-SCN-11-B;
FR-020, FR-021, FR-023, DATA-16; ALG-22, ALG-15).

Completion criterion: disabling all cleanup ops reproduces the scan_mm hash; re-applying them
yields the identical hash. A rejected op stops the replay and produces no geometry. Synthetic
geometry only: a closed box with a separate small triangle (stray scan debris).
"""

import hashlib
from typing import Any

import numpy as np

from jude_kernel.core import Frame, MeshArrays, OpStatus
from jude_kernel.core.jarr import encode_mesh
from jude_kernel.k08_replay import mesh_geometry_sha256
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.cleanup import PREPARED_OUTPUT, SCAN_CLEANUP, cleanup_handler
from jude_worker.jobs.handlers import make_handlers

DIGEST = "sha256:" + "a" * 64
REMOVE = "cleanup.remove_faces"


def scan_mm() -> MeshArrays:
    """A 40 mm box (12 faces, ids 0-11) and a stray triangle (face 12) away from it."""
    v = [[x, y, z] for x in (0.0, 40.0) for y in (0.0, 40.0) for z in (0.0, 40.0)]
    f = [[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
         [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]]  # fmt: skip
    v += [[100.0, 0.0, 0.0], [101.0, 0.0, 0.0], [100.0, 1.0, 0.0]]
    f += [[8, 9, 10]]
    return MeshArrays.create(np.array(v), np.array(f), frame=Frame.F_SCAN)


def op(
    seq: int, params: dict[str, Any], *, enabled: bool = True, kind: str = REMOVE
) -> dict[str, Any]:
    return {"seq": seq, "type": kind, "op_version": 1, "params": params, "enabled": enabled}


def run(ops: Any) -> Any:
    blob = encode_mesh(scan_mm())
    sha = hashlib.sha256(blob).hexdigest()
    return cleanup_handler(DIGEST)({"inputs": [sha], INPUT_BLOBS: {sha: blob},
                                    "params": {"scan_id": "s", "ops": ops}})  # fmt: skip


def prepared_sha(out: Any) -> str:
    mesh = out.outputs.get(PREPARED_OUTPUT)
    return mesh_geometry_sha256(mesh) if mesh is not None else out.report["input_geometry_sha256"]


def test_completion_criterion_disable_all_gives_scan_mm_and_reapply_is_identical() -> None:
    mm_sha = mesh_geometry_sha256(scan_mm())
    applied = run([op(1, {"face_ids": [12]})])
    assert applied.status is OpStatus.OK
    assert prepared_sha(applied) != mm_sha
    assert applied.report["prepared"]["geometry_sha256"] == prepared_sha(applied)
    disabled = run([op(1, {"face_ids": [12]}, enabled=False)])
    assert disabled.outputs == {}  # no new geometry: scan_prepared is scan_mm
    assert prepared_sha(disabled) == mm_sha == disabled.report["prepared"]["geometry_sha256"]
    assert [s["status"] for s in disabled.report["steps"]] == ["skipped"]
    again = run([op(1, {"face_ids": [12]})])
    assert prepared_sha(again) == prepared_sha(applied)  # re-application: identical hash
    assert encode_mesh(again.outputs[PREPARED_OUTPUT]) == encode_mesh(
        applied.outputs[PREPARED_OUTPUT]
    )


def test_no_ops_is_scan_mm() -> None:
    out = run([])
    assert out.status is OpStatus.OK and out.outputs == {}
    assert prepared_sha(out) == mesh_geometry_sha256(scan_mm())


def test_ops_apply_in_seq_order_each_on_the_previous_output() -> None:
    # op 1 removes the stray triangle (face 12); op 2's ids name faces of op 1's output
    out = run([op(1, {"face_ids": [12]}), op(2, {"face_ids": [0, 1]})])
    assert out.status is OpStatus.OK
    steps = out.report["steps"]
    assert [(s["seq"], s["status"], s["n_faces"]) for s in steps] == [(1, "ok", 12), (2, "ok", 10)]
    assert out.outputs[PREPARED_OUTPUT].n_faces == 10
    # the removed set is retained in the op itself (DATA-16): its params


def test_a_skipped_op_leaves_the_next_ops_input_unchanged() -> None:
    a = run([op(1, {"face_ids": [12]}), op(2, {"face_ids": [0]}, enabled=False),
             op(3, {"face_ids": [1]})])  # fmt: skip
    b = run([op(1, {"face_ids": [12]}), op(3, {"face_ids": [1]})])
    assert prepared_sha(a) == prepared_sha(b)
    assert [s["status"] for s in a.report["steps"]] == ["ok", "skipped", "ok"]


def test_a_rejected_op_stops_the_replay_without_geometry() -> None:
    out = run([op(1, {"face_ids": [12]}), op(2, {"face_ids": [99]}), op(3, {"face_ids": [0]})])
    assert out.status is OpStatus.REJECTED
    assert out.outputs == {}
    assert out.reason_code == "PARAM_INVALID"  # face 99 is not in op 2's input
    statuses = [(s["seq"], s["status"]) for s in out.report["steps"]]
    assert statuses == [(1, "ok"), (2, "rejected"), (3, "not_run")]
    assert out.report["steps"][1]["reason_code"] == "PARAM_INVALID"


def test_unknown_ops_and_malformed_payloads_are_rejected() -> None:
    unknown = run([op(1, {}, kind="cleanup.nope")])
    assert unknown.status is OpStatus.REJECTED and unknown.reason_code == "OP_UNKNOWN"
    for bad in (None, "ops", [3]):
        out = run(bad)
        assert out.status is OpStatus.REJECTED and out.reason_code == "PARAM_INVALID"


def test_registered() -> None:
    assert SCAN_CLEANUP == "scan.cleanup.v1"
    assert SCAN_CLEANUP in make_handlers(DIGEST)
