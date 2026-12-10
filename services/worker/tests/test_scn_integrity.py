"""UT-FN-SCN-05: the ``scan.integrity.v1`` handler (TSK-SCN-05-J; FR-013, FR-171; IDR-22).

Completion criterion: on the VER-08 defect meshes (T3) every seeded defect is reported with the
correct count; clean phantoms (T1, T2) report 0 self-intersections. The counts are the FN-KVL
functions' own, read the same way as their kernel tests read the fixture metadata: duplicate
faces are self-intersecting pairs, a flipped face has three inconsistent edges, an unwelded
coincident vertex opens a boundary loop.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from jude_kernel.core import OpStatus, decode_mesh
from jude_kernel.core.jarr import encode_mesh
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.scn import SCAN_INTEGRITY, import_mesh, integrity_handler

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
DIGEST = "sha256:" + "f" * 64
BUDGET = 10_000_000


def t3(name: str) -> tuple[bytes, dict[str, Any]]:
    meta = json.loads((FIXTURES / "T3" / f"{name}.json").read_text(encoding="utf-8"))["defects"]
    return (FIXTURES / "T3" / name / "mesh.jarr").read_bytes(), meta


def run(blob: bytes, params: dict[str, Any] | None = None) -> Any:
    sha = hashlib.sha256(blob).hexdigest()
    given = {"scan_id": "s", "max_pairs": BUDGET} if params is None else params
    payload = {"inputs": [sha], INPUT_BLOBS: {sha: blob}, "params": given}
    return integrity_handler(DIGEST)(payload)


def report(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    blob, meta = t3(name)
    r = run(blob)
    assert r.status is OpStatus.OK, r.reason_code
    return dict(r.report), meta


# --- completion criterion: every seeded defect with its count ------------------------------------


def test_degenerate_faces() -> None:
    r, d = report("degenerate_faces")
    assert r["degenerate_faces"] == d["degenerate_faces"] == 3


def test_duplicate_faces() -> None:
    r, d = report("duplicate_faces")
    assert r["self_intersecting_pairs"] == d["duplicate_faces"] == 5


def test_duplicate_vertices() -> None:
    r, d = report("duplicate_vertices")
    assert r["boundary_loops"] == d["boundary_loops"] == 5


def test_extra_component() -> None:
    r, d = report("extra_component")
    assert r["components"] == d["components"] == 2


def test_flipped_faces() -> None:
    r, d = report("flipped_faces")
    assert r["inconsistent_edges"] == 3 * d["flipped_faces"] == 15
    assert r["orientation_consistent"] is False


@pytest.mark.parametrize("name", ["ghost_layer", "ghost_layer_crossing"])
def test_ghost_layers(name: str) -> None:
    r, d = report(name)
    assert r["components"] == d["components"] == 2
    assert (r["self_intersecting_pairs"] > 0) is d.get("self_intersecting", False)


def test_hole() -> None:
    r, d = report("hole_one_ring")
    assert r["boundary_loops"] == d["boundary_loops"] == 1
    assert r["longest_loop_mm"] > 0 and r["watertight"] is False


def test_nonmanifold_edge() -> None:
    r, d = report("nonmanifold_edge")
    assert r["non_manifold_edges"] == d["nonmanifold_edges"] == 1
    assert len(r["samples"]["non_manifold_edges"]) == 1


def test_nonmanifold_vertex() -> None:
    r, d = report("nonmanifold_vertex")
    assert r["non_manifold_vertices"] == d["nonmanifold_vertices"] == 1
    assert r["isolated_vertices"] == d["unused_vertices"] == 1


def test_self_intersection() -> None:
    r, d = report("self_intersection")
    assert d["self_intersecting"] and r["self_intersecting_pairs"] > 0
    assert r["samples"]["self_intersections"]


# --- completion criterion: clean phantoms --------------------------------------------------------


@pytest.mark.parametrize("path", ["T1/icosphere_s4_r75", "T1/ellipsoid_s4", "T1/torus_R60_r20",
                                  "T2/cap_planar_z-20", "T2/cap_wavy"])  # fmt: skip
def test_clean_phantoms_report_no_self_intersection(path: str) -> None:
    imported, reason, _ = import_mesh((FIXTURES / path / "mesh.stl").read_bytes(), 10_000_000)
    assert reason is None and imported is not None and imported.mesh is not None
    r = run(encode_mesh(imported.mesh))
    assert r.status is OpStatus.OK
    rep = r.report
    assert rep["self_intersecting_pairs"] == 0
    assert (rep["non_manifold_edges"], rep["non_manifold_vertices"], rep["degenerate_faces"]) == (
        0, 0, 0)  # fmt: skip
    assert rep["orientation_consistent"] is True and rep["components"] == 1
    assert rep["triangles"] == imported.mesh.n_faces and len(rep["bbox_mm"]) == 3


def test_a_closed_phantom_is_watertight_with_its_extents() -> None:
    imported, _, _ = import_mesh((FIXTURES / "T1/icosphere_s4_r75/mesh.stl").read_bytes(), 10**7)
    assert imported is not None and imported.mesh is not None
    rep = run(encode_mesh(imported.mesh)).report
    assert rep["watertight"] is True and rep["boundary_loops"] == 0
    assert all(149.0 < e <= 150.0 for e in rep["bbox_mm"])  # diameter 150 mm (r = 75)


# --- the budget is never defaulted and never reported as zero ------------------------------------


def test_over_the_budget_is_refused_never_zero() -> None:
    blob, _ = t3("self_intersection")
    r = run(blob, {"scan_id": "s", "max_pairs": 1})
    assert (r.status, r.reason_code) == (OpStatus.REJECTED, "SELF_INTERSECTION_TIMEOUT")
    assert "self_intersecting_pairs" not in r.report and r.report["max_pairs"] == 1


@pytest.mark.parametrize(
    ("budget", "code"),
    [
        (None, "PARAM_NOT_SET"),
        (0, "PARAM_INVALID"),
        (True, "PARAM_INVALID"),
        ("9", "PARAM_INVALID"),
    ],
)
def test_the_budget_is_never_defaulted(budget: Any, code: str) -> None:
    blob, _ = t3("hole_one_ring")
    params = {"scan_id": "s"} if budget is None else {"scan_id": "s", "max_pairs": budget}
    r = run(blob, params)
    assert (r.status, r.reason_code, r.op_type) == (OpStatus.REJECTED, code, "scan.integrity")


def test_registered() -> None:
    assert SCAN_INTEGRITY in make_handlers(DIGEST)
    assert decode_mesh(t3("hole_one_ring")[0]).n_faces > 0
