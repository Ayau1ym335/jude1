"""UT-FN-AUD-04: audit filter rules and query shape (TSK-AUD-04-B; FR-122).

The queries run on Postgres: tests/integration/test_aud_log_view_db.py.
"""

from datetime import UTC, datetime, timedelta

import pytest

from jude_api.domain.aud import log_view
from jude_api.domain.aud.log_view import AuditFilter
from jude_api.platform.authz import matrix
from jude_api.platform.errors import ApiError

T = datetime(2026, 12, 1, tzinfo=UTC)


def where(sql: str) -> str:
    return sql[sql.index("WHERE") : sql.index("ORDER BY") if "ORDER BY" in sql else None].strip()


def test_completion_criterion_view_and_csv_share_one_where_clause() -> None:
    """The count (the view's total) and the rows (the CSV) filter identically."""
    assert where(log_view._COUNT_SQL) == where(log_view._SELECT_SQL)


@pytest.mark.parametrize(
    ("flt", "details"),
    [
        (AuditFilter(type="case.nonsense"), ["type"]),
        (AuditFilter(at_from=datetime(2026, 12, 1)), ["at_from"]),
        (AuditFilter(at_to=datetime(2026, 12, 1)), ["at_to"]),
        (AuditFilter(at_from=T, at_to=T - timedelta(seconds=1)), ["at_from > at_to"]),
        (AuditFilter(type="x", at_from=datetime(2026, 1, 1)), ["type", "at_from"]),
    ],
)
def test_invalid_filters_are_refused(flt: AuditFilter, details: list[str]) -> None:
    with pytest.raises(ApiError) as err:
        flt.check()
    assert err.value.code == "INVALID_FILTER" and err.value.http_status == 422
    assert [g.detail for g in err.value.gates] == details


def test_valid_filters_pass_unchanged() -> None:
    flt = AuditFilter(case_id="J-00000AAA", type="case.created", at_from=T, at_to=T)
    assert flt.check() is flt  # an equal range is one instant, inclusive
    assert AuditFilter().params() == {"case": None, "user": None, "type": None, "from": None,
                                      "to": None}  # fmt: skip


def test_only_the_clinic_admin_reads_the_log() -> None:
    assert matrix().allowed("clinic_admin", "FN-AUD-04")
    assert not matrix().allowed("technician", "FN-AUD-04")
