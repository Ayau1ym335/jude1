"""UT-FN-CFG-08: the real-patient-data gate (TSK-CFG-08-B; SEC-17, VER-22).

Completion criterion (gate part): with the flag false, an upload is refused with
REAL_DATA_DISABLED. The publish side (enabling needs both record IDs; enabling is logged) runs
on Postgres: tests/integration/test_cfg_privacy_gate_db.py.
"""

from typing import Any

import pytest

from jude_api.domain.cfg.active import ActiveConfig
from jude_api.domain.cfg.privacy_gate import ensure_real_data_allowed
from jude_api.domain.cfg.schema import NOT_SET, empty_document
from jude_api.platform.errors import ApiError

RECORDS = {"decision_record_id": "DR-2026-11-12", "ver22_record_id": "VER22-0001"}


def cfg(version: int | None = 3, **sections: Any) -> ActiveConfig:
    if version is None:
        return ActiveConfig(None, None)
    doc = empty_document(test_only=False)
    doc["sections"].update(sections)
    return ActiveConfig(version, doc)


def refused(c: ActiveConfig, environment: str = "production") -> tuple[str, list[str | None]]:
    with pytest.raises(ApiError) as err:
        ensure_real_data_allowed(c, environment)
    return err.value.code, [g.detail for g in err.value.gates]


def test_completion_criterion_flag_false_refuses_real_data() -> None:
    assert refused(cfg(real_patient_data_enabled=False, privacy_records=RECORDS)) == (
        "REAL_DATA_DISABLED", ["real_patient_data_enabled"])  # fmt: skip


@pytest.mark.parametrize("flag", [1, "true", "yes", [True]])
def test_only_the_boolean_true_opens_the_gate(flag: Any) -> None:
    """A hand-edited row is not trusted: anything but the JSON boolean true stays closed."""
    c = cfg(real_patient_data_enabled=flag, privacy_records=RECORDS)
    assert refused(c) == ("REAL_DATA_DISABLED", ["real_patient_data_enabled"])


def test_enabled_with_both_records_lets_real_data_in() -> None:
    state = ensure_real_data_allowed(cfg(real_patient_data_enabled=True, privacy_records=RECORDS),
                                     "production")  # fmt: skip
    assert (state.basis, state.config_version) == ("enabled", 3)


@pytest.mark.parametrize("version", [None, 3])
def test_an_unset_gate_is_never_open(version: int | None) -> None:
    """No active version, or the flag NOT_SET: CONFIG_NOT_SET naming the key (DEC-029)."""
    assert refused(cfg(version)) == ("CONFIG_NOT_SET", ["real_patient_data_enabled"])


@pytest.mark.parametrize(
    "records",
    [NOT_SET, {}, {"decision_record_id": "DR-1"},
     {"decision_record_id": " ", "ver22_record_id": "V"},
     {"decision_record_id": "DR-1", "ver22_record_id": 7}],
)  # fmt: skip
def test_enabled_without_both_records_stays_closed(records: Any) -> None:
    """Publish refuses this (PRIVACY_RECORD_REQUIRED); the gate does not trust that alone."""
    c = cfg(real_patient_data_enabled=True, privacy_records=records)
    assert refused(c) == ("REAL_DATA_DISABLED", ["privacy_records"])


@pytest.mark.parametrize("flag", [False, True, NOT_SET])
def test_a_test_environment_holds_synthetic_data_only_and_passes(flag: Any) -> None:
    state = ensure_real_data_allowed(cfg(real_patient_data_enabled=flag), "test")
    assert state.basis == "synthetic_environment"
    assert ensure_real_data_allowed(cfg(None), "test").config_version is None


def test_the_refusal_is_a_409_with_its_message() -> None:
    with pytest.raises(ApiError) as err:
        ensure_real_data_allowed(cfg(real_patient_data_enabled=False), "production")
    assert err.value.http_status == 409
