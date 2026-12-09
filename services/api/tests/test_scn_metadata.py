"""UT-FN-SCN-09: scan metadata values (TSK-SCN-09-B; DATA-01, FR-181).

Recording, the lock and corrections run on Postgres: tests/integration/test_scn_metadata_db.py.
"""

from datetime import date
from typing import Any

import pytest

from jude_api.domain.scn.metadata import FIELDS, TEXT_MAX, as_json, normalise
from jude_api.platform.authz import matrix
from jude_api.platform.errors import ApiError


def test_unknown_is_stored_as_null_and_shown_as_unknown() -> None:
    for field in FIELDS:
        assert normalise(field, "unknown", "/p") is None
    assert as_json(None) == "unknown"
    assert as_json(date(2026, 11, 30)) == "2026-11-30" and as_json(3) == 3


@pytest.mark.parametrize(
    ("field", "raw", "stored"),
    [("device", "  Scanner  ", "Scanner"), ("attempts", 1, 1),
     ("acquisition_date", "2026-11-30", date(2026, 11, 30)),
     ("acquisition_date", date(2026, 1, 2), date(2026, 1, 2)), ("cap", "x" * TEXT_MAX, "x" * 200)],
)  # fmt: skip
def test_values(field: str, raw: Any, stored: Any) -> None:
    assert normalise(field, raw, "/p") == stored


@pytest.mark.parametrize(
    ("field", "raw", "code"),
    [("device", "", "REQUEST_INVALID"), ("device", " ", "REQUEST_INVALID"),
     ("device", None, "REQUEST_INVALID"), ("device", 3, "REQUEST_INVALID"),
     ("device", "x" * 201, "FIELD_TOO_LONG"), ("attempts", 0, "REQUEST_INVALID"),
     ("attempts", True, "REQUEST_INVALID"), ("attempts", "1", "REQUEST_INVALID"),
     ("acquisition_date", "2026-1-30", "REQUEST_INVALID"),
     ("acquisition_date", "2026-02-30", "REQUEST_INVALID"),
     ("acquisition_date", 20261130, "REQUEST_INVALID"),
     ("acquisition_date", None, "REQUEST_INVALID")],
)  # fmt: skip
def test_no_empty_or_malformed_value(field: str, raw: Any, code: str) -> None:
    with pytest.raises(ApiError) as e:
        normalise(field, raw, "/p")
    assert e.value.code == code


def test_only_technicians_record_metadata() -> None:
    assert matrix().allowed("technician", "FN-SCN-09")
    assert not matrix().allowed("clinic_admin", "FN-SCN-09")
