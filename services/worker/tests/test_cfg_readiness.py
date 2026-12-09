"""UT-FN-CFG-07: the pilot-readiness report (TSK-CFG-07-J; FR-140, FR-014, FR-172).

The database guard, the start-up refusals and the command run on Postgres:
services/api/tests/integration/test_cfg_safety_db.py.
"""

from typing import Any

from jude_worker.jobs.cfg import not_set_keys, readiness_report

DOC: dict[str, Any] = {
    "schema": "config/1",
    "test_only": False,
    "sections": {
        "time_zone": "Asia/Almaty",
        "display_decimals": "NOT_SET",
        "positive_base": {"base_point": [0.0, 0.0, 0.0], "extension_mm": "NOT_SET"},
        "quality_gate": {"metrics": [{"metric": "m", "threshold": "NOT_SET", "action": "warn"},
                                     {"metric": "n", "threshold": 1.0, "action": "NOT_SET"}]},
        "security": "NOT_SET",
    },
}  # fmt: skip


def test_completion_criterion_the_report_lists_every_not_set_key_sorted() -> None:
    assert not_set_keys(DOC) == [
        "display_decimals",
        "positive_base/extension_mm",
        "quality_gate/metrics/0/threshold",
        "quality_gate/metrics/1/action",
        "security",
    ]
    shuffled = {"sections": {"b": "NOT_SET", "a": {"z": "NOT_SET", "y": "NOT_SET"}}}
    assert not_set_keys(shuffled) == ["a/y", "a/z", "b"]
    assert not_set_keys(None) == [] == not_set_keys({"sections": {"a": 1, "b": {"c": [2]}}})


def test_ready_only_with_an_active_version_and_nothing_not_set() -> None:
    report = readiness_report("test", 3, DOC, any_test_only=False)
    assert report == {"environment": "test", "config_version": 3, "test_only": False,
                      "no_active_version": False, "not_set_keys": not_set_keys(DOC),
                      "ready": False}  # fmt: skip
    complete = {**DOC, "sections": {"time_zone": "Asia/Almaty"}}
    assert readiness_report("production", 4, complete, any_test_only=False)["ready"] is True
    none = readiness_report("production", None, None, any_test_only=False)
    assert (none["no_active_version"], none["ready"], none["not_set_keys"]) == (True, False, [])


def test_a_test_value_is_never_ready_in_production() -> None:
    complete = {**DOC, "sections": {"time_zone": "Asia/Almaty"}}
    assert readiness_report("production", 4, complete, any_test_only=True)["ready"] is False
    flagged = {**complete, "test_only": True}
    assert readiness_report("production", 4, flagged, any_test_only=False)["ready"] is False
    assert readiness_report("test", 4, flagged, any_test_only=True)["ready"] is True
