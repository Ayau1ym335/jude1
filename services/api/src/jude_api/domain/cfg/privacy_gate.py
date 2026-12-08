"""FN-CFG-08 Real-patient-data gate (TSK-CFG-08-B; SEC-17, VER-22, STK-06).

Real scans may only be uploaded once the privacy approvals exist: the decision record
(DR-2026-11-12) and the VER-22 inspection record. Until then the deployment holds synthetic data
only (CLAUDE.md, EXT-01).

**Setting.** ``real_patient_data_enabled`` (bool) with ``privacy_records`` {decision_record_id,
ver22_record_id}, both controlled sections. Changing them is FN-CFG-02:
- enabling without both record IDs is refused (422 PRIVACY_RECORD_REQUIRED, ``publish.py``);
- the change is audited (``config.published``, controlled, with its diff hash);
- with second-person approval on, it waits for another technician (FN-CFG-03).

**Gate** (``ensure_real_data_allowed``), called by every path that brings a scan in (FN-SCN-01
step 1, after CASE_ARCHIVED and CONSENT_REF_MISSING):
1. a **test** environment (JUDE_ENVIRONMENT=test) holds synthetic data only and passes
   (FN-SCN-01 precondition "environment flagged synthetic/test");
2. otherwise the active configuration decides, through the FN-CFG-04 resolver:
   - no active version or the flag NOT_SET -> 409 CONFIG_NOT_SET naming the key (never
     open by default, DEC-029);
   - ``false`` -> 409 REAL_DATA_DISABLED;
   - ``true`` -> allowed, if both record IDs are present (the publish check, repeated here so
     a hand-edited row cannot open the gate) -> else 409 REAL_DATA_DISABLED.

The result carries the configuration version, to be stored with the upload (DATA-11).
"""

from dataclasses import dataclass
from typing import Any, Final

from jude_api.domain.cfg.active import ActiveConfig, require
from jude_api.domain.cfg.schema import NOT_SET
from jude_api.platform.errors import ApiError, Gate

FLAG: Final = "real_patient_data_enabled"
RECORDS: Final = "privacy_records"
TEST_ENVIRONMENT: Final = "test"


@dataclass(frozen=True)
class GateState:
    """Why real data may come in: ``synthetic_environment`` or ``enabled`` (with the version)."""

    basis: str
    config_version: int | None


def _records_present(records: Any) -> bool:
    return (
        isinstance(records, dict)
        and all(isinstance(records.get(k), str) and records[k].strip()
                for k in ("decision_record_id", "ver22_record_id"))
    )  # fmt: skip


def ensure_real_data_allowed(cfg: ActiveConfig, environment: str) -> GateState:
    """FN-CFG-08 step 3: may a scan be accepted here, now? Refuses with the reason otherwise."""
    if environment == TEST_ENVIRONMENT:
        return GateState("synthetic_environment", cfg.version)
    resolved = require(cfg, FLAG)  # 409 CONFIG_NOT_SET when unset
    if resolved[FLAG] is not True:
        raise ApiError("REAL_DATA_DISABLED", gates=[Gate("REAL_DATA_DISABLED", detail=FLAG)])
    records = cfg.document["sections"].get(RECORDS, NOT_SET) if cfg.document else NOT_SET
    if not _records_present(records):
        raise ApiError("REAL_DATA_DISABLED", gates=[Gate("REAL_DATA_DISABLED", detail=RECORDS)])
    return GateState("enabled", resolved.config_version)
