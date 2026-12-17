"""UT-FN-SCN-06 (API side): the integrity report's values under the configuration's metric names
(TSK-SCN-06-J). Every metric config/1 can configure has a report key; a closed mesh's longest
boundary perimeter is 0 mm; nothing that is not a number becomes a value.
"""

from jude_api.domain.cfg.schema import QUALITY_METRICS
from jude_api.domain.scn.gate import REPORT_KEY, gate_metrics

REPORT = {
    "triangles": 1200, "boundary_edges": 14, "boundary_loops": 2, "longest_loop_mm": 41.5,
    "non_manifold_edges": 1, "non_manifold_vertices": 0, "degenerate_faces": 3, "components": 2,
    "inconsistent_edges": 0, "self_intersecting_pairs": 5, "watertight": False,
}  # fmt: skip


def test_every_configurable_metric_maps_to_a_report_value() -> None:
    assert set(REPORT_KEY) == set(QUALITY_METRICS)
    assert gate_metrics(REPORT) == {
        "boundary_edges": 14, "boundary_loops": 2, "longest_boundary_perimeter_mm": 41.5,
        "non_manifold_edges": 1, "non_manifold_vertices": 0, "degenerate_faces": 3,
        "components": 2, "inconsistent_edges": 0, "self_intersecting_pairs": 5,
    }  # fmt: skip


def test_a_mesh_without_boundary_loops_has_no_boundary_perimeter() -> None:
    closed = {**REPORT, "boundary_loops": 0, "boundary_edges": 0, "longest_loop_mm": None}
    assert gate_metrics(closed)["longest_boundary_perimeter_mm"] == 0.0


def test_a_missing_or_non_numeric_value_is_left_out_never_zero() -> None:
    odd = {**REPORT, "longest_loop_mm": None, "components": True, "degenerate_faces": "3"}
    del odd["boundary_edges"]
    out = gate_metrics(odd)
    # loops exist but no length was measured: not 0
    for name in ("longest_boundary_perimeter_mm", "components", "degenerate_faces",
                 "boundary_edges"):  # fmt: skip
        assert name not in out
