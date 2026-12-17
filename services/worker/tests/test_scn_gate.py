"""UT-FN-SCN-06: the ``scan.gate.v1`` handler (TSK-SCN-06-J; FR-014, UR-08; DEC-029).

Completion criterion: with test-only thresholds a metric at T passes and at T + 1 unit triggers
the configured action. Overall: block if any block, warn if any warn, else pass. An unset gate is
CONFIG_NOT_SET, never a pass; malformed inputs are PARAM_INVALID. No geometry, no randomness:
the same payload gives the same report. Every threshold here is a test value, not a clinic's.
"""

from typing import Any

import pytest

from jude_kernel.core import OpStatus
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.scn import SCAN_GATE, evaluate_gate, gate_handler

DIGEST = "sha256:" + "9" * 64
METRICS = {"components": 3, "self_intersecting_pairs": 0, "longest_boundary_perimeter_mm": 41.5,
           "degenerate_faces": 2}  # fmt: skip


def gate(*items: tuple[str, float, str]) -> dict[str, Any]:
    return {"metrics": [{"metric": m, "threshold": t, "action": a} for m, t, a in items]}


def run(params: dict[str, Any]) -> Any:
    return gate_handler(DIGEST)({"inputs": [], "params": {"scan_id": "s", **params}})


@pytest.mark.parametrize("action", ["block", "warn"])
def test_completion_criterion_at_t_passes_and_at_t_plus_one_unit_acts(action: str) -> None:
    at = evaluate_gate(METRICS, gate(("components", 3, action)))
    above = evaluate_gate({**METRICS, "components": 4}, gate(("components", 3, action)))
    assert at is not None and above is not None
    assert at["per_metric"][0]["result"] == "pass" and at["overall"] == "pass"
    assert above["per_metric"][0]["result"] == action and above["overall"] == action
    # a length in mm: T passes, T + 1 mm acts
    length = gate(("longest_boundary_perimeter_mm", 41.5, action))
    assert evaluate_gate(METRICS, length)["overall"] == "pass"  # type: ignore[index]
    longer = {**METRICS, "longest_boundary_perimeter_mm": 42.5}
    assert evaluate_gate(longer, length)["overall"] == action  # type: ignore[index]


def test_overall_is_block_over_warn_over_pass_and_keeps_the_configured_order() -> None:
    cfg = gate(("degenerate_faces", 1, "warn"), ("components", 1, "block"),
               ("self_intersecting_pairs", 0, "block"))  # fmt: skip
    out = evaluate_gate(METRICS, cfg)
    assert out == {
        "overall": "block",
        "per_metric": [
            {"metric": "degenerate_faces", "value": 2, "threshold": 1, "action": "warn",
             "result": "warn"},
            {"metric": "components", "value": 3, "threshold": 1, "action": "block",
             "result": "block"},
            {"metric": "self_intersecting_pairs", "value": 0, "threshold": 0, "action": "block",
             "result": "pass"},
        ],
    }  # fmt: skip
    warn_only = gate(("degenerate_faces", 1, "warn"), ("components", 5, "block"))
    assert evaluate_gate(METRICS, warn_only)["overall"] == "warn"  # type: ignore[index]
    assert evaluate_gate(METRICS, gate(("components", 5, "block")))["overall"] == "pass"  # type: ignore[index]


def test_the_handler_reports_the_result_with_the_config_version() -> None:
    out = run({"metrics": METRICS, "quality_gate": gate(("components", 2, "warn")),
               "config_version": 7})  # fmt: skip
    assert out.status is OpStatus.OK
    assert out.op_type == "scan.gate"
    assert out.report["overall"] == "warn"
    assert out.report["config_version"] == 7
    assert out.outputs == {}  # no geometry is produced


def test_an_unset_gate_is_config_not_set_never_a_pass() -> None:
    out = run({"metrics": METRICS})
    assert out.status is OpStatus.REJECTED
    assert out.reason_code == "CONFIG_NOT_SET"


@pytest.mark.parametrize(
    "params",
    [
        {"metrics": METRICS, "quality_gate": gate(("components", 1, "stop"))},
        {"metrics": METRICS, "quality_gate": gate(("components", "1", "warn"))},  # type: ignore[arg-type]
        {"metrics": METRICS, "quality_gate": gate(("components", True, "warn"))},
        {"metrics": METRICS, "quality_gate": gate(("components", float("nan"), "warn"))},
        {"metrics": METRICS, "quality_gate": gate(("components", float("inf"), "warn"))},
        {"metrics": METRICS, "quality_gate": {"metrics": "components"}},
        {"metrics": METRICS, "quality_gate": "NOT_SET"},
        {"metrics": [3], "quality_gate": gate(("components", 1, "warn"))},
        # a configured metric the report did not measure, or measured as a non-number
        {"metrics": METRICS, "quality_gate": gate(("boundary_edges", 1, "warn"))},
        {"metrics": {"components": True}, "quality_gate": gate(("components", 1, "warn"))},
        {"metrics": {"components": None}, "quality_gate": gate(("components", 1, "warn"))},
    ],
)
def test_malformed_inputs_are_param_invalid(params: dict[str, Any]) -> None:
    out = run(params)
    assert out.status is OpStatus.REJECTED
    assert out.reason_code == "PARAM_INVALID"


def test_deterministic_and_registered() -> None:
    params = {"metrics": METRICS, "quality_gate": gate(("components", 2, "block")),
              "config_version": 3}  # fmt: skip
    assert run(params).report == run(params).report
    assert SCAN_GATE == "scan.gate.v1"
    assert SCAN_GATE in make_handlers(DIGEST)
