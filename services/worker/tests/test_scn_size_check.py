"""UT-FN-SCN-08: the ``scan.size_check.v1`` handler (TSK-SCN-08-J; FR-012; IDR-24).

Completion criterion: a mesh scaled x10 (a scan confirmed in cm instead of mm) triggers the
warning. Extents and range are compared sorted, largest first; bounds are included; an unset
range is a notice, not a block. Synthetic geometry only.
"""

import hashlib
from typing import Any

import numpy as np
import pytest

from jude_kernel.core import Frame, MeshArrays, OpStatus
from jude_kernel.core.jarr import encode_mesh
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.scn import SCAN_SIZE_CHECK, size_check, size_check_handler

DIGEST = "sha256:" + "8" * 64
RANGE = {"min": [100.0, 100.0, 100.0], "max": [200.0, 200.0, 200.0]}  # a test-only range


def box(dx: float, dy: float, dz: float) -> MeshArrays:
    """A closed box with these extents (12 triangles)."""
    v = np.array([[x, y, z] for x in (0.0, dx) for y in (0.0, dy) for z in (0.0, dz)])
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                  [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])  # fmt: skip
    return MeshArrays.create(v, f, frame=Frame.F_SCAN)


def run(mesh: MeshArrays, params: dict[str, Any]) -> Any:
    blob = encode_mesh(mesh)
    sha = hashlib.sha256(blob).hexdigest()
    return size_check_handler(DIGEST)({"inputs": [sha], INPUT_BLOBS: {sha: blob},
                                       "params": {"scan_id": "s", **params}})  # fmt: skip


def test_completion_criterion_a_mesh_scaled_by_ten_is_outside() -> None:
    head = box(150.0, 120.0, 130.0)
    r = run(head, {"plausible_bbox_mm": RANGE, "config_version": 3})
    assert r.status is OpStatus.OK
    assert (r.report["outcome"], r.report["extents_mm"]) == ("within", [150.0, 130.0, 120.0])
    scaled = MeshArrays.create(np.asarray(head.V) * 10.0, head.F, frame=Frame.F_SCAN)
    r = run(scaled, {"plausible_bbox_mm": RANGE, "config_version": 3})
    assert (r.report["outcome"], r.report["config_version"]) == ("outside", 3)
    assert r.report["range_mm"] == {"min": [100.0, 100.0, 100.0], "max": [200.0, 200.0, 200.0]}


def test_extents_and_range_are_compared_sorted() -> None:
    plausible = {"min": [50.0, 140.0, 90.0], "max": [70.0, 160.0, 110.0]}  # in any axis order
    r = size_check(box(60.0, 100.0, 150.0), plausible)  # extents in another axis order
    assert r["outcome"] == "within" and r["extents_mm"] == [150.0, 100.0, 60.0]
    assert r["range_mm"] == {"min": [140.0, 90.0, 50.0], "max": [160.0, 110.0, 70.0]}
    assert size_check(box(60.0, 100.0, 171.0), plausible)["outcome"] == "outside"


def test_bounds_are_included() -> None:
    assert size_check(box(100.0, 100.0, 200.0), RANGE)["outcome"] == "within"
    assert size_check(box(99.0, 150.0, 150.0), RANGE)["outcome"] == "outside"
    assert size_check(box(150.0, 150.0, 201.0), RANGE)["outcome"] == "outside"


def test_unset_range_is_not_configured() -> None:
    r = run(box(1500.0, 1200.0, 1300.0), {})
    assert r.status is OpStatus.OK and r.report["outcome"] == "not_configured"
    assert "range_mm" not in r.report and r.report["config_version"] is None


@pytest.mark.parametrize(
    "bad",
    [{"min": [1, 2]}, {"min": [1, 2, 3], "max": [1, 2]}, {"min": [1, 2, -3], "max": [4, 5, 6]},
     {"min": [1, 2, True], "max": [4, 5, 6]}, "range", {"min": ["1", 2, 3], "max": [4, 5, 6]}],
)  # fmt: skip
def test_a_malformed_range_is_rejected(bad: Any) -> None:
    r = run(box(1.0, 1.0, 1.0), {"plausible_bbox_mm": bad})
    assert (r.status, r.reason_code, r.op_type) == (OpStatus.REJECTED, "PARAM_INVALID",
                                                    "scan.size_check")  # fmt: skip


def test_registered() -> None:
    assert SCAN_SIZE_CHECK in make_handlers(DIGEST)
