"""FN-AUD-04 View and filter audit log (TSK-AUD-04-B; FR-122, NFR-08).

The clinic admin inspects who did what: a paged list of audit events, newest first, filtered by
case, user, event type and a UTC date range.

1. **Filters** (``AuditFilter``): every one optional, combined with AND. ``type`` must be a
   catalogued event type, and ``at_from`` <= ``at_to`` (both inclusive, timezone-aware);
   otherwise 422 INVALID_FILTER naming the filter. The queries use the indexes of migration
   0013: (case_id, at_utc), (user_id), (type).
2. **Rows:** seq, UTC time, type, user and role, object (type, id, version), case, UI session
   and the before/after summaries. Times are returned in UTC; the browser shows them in the
   clinic's time zone with the FN-UIX-06 formatter (NFR-08), like every other time.

**One filter, two outputs.** ``count_events`` and ``select_events`` share one WHERE clause and
the parameters of one ``AuditFilter``; the CSV export (FN-AUD-05) uses them unchanged, so the view's
total always equals the CSV's row count.

**Access.** The API role has no access to the audit schema (ADR-012). The read switches to
``audit_append`` (which holds SELECT on the log) for the query, inside the caller's transaction,
and back, as the append does.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
import uuid

import psycopg

from jude_api.platform.aud import APPEND_ROLE, event_types
from jude_api.platform.errors import ApiError, Gate

MAX_PAGE_SIZE: Final = 200


@dataclass(frozen=True)
class AuditFilter:
    case_id: str | None = None
    user_id: uuid.UUID | None = None
    type: str | None = None
    at_from: datetime | None = None
    at_to: datetime | None = None

    def check(self) -> "AuditFilter":
        """The filter itself, or 422 INVALID_FILTER naming each bad field."""
        bad = []
        if self.type is not None and self.type not in event_types():
            bad.append(Gate("INVALID_FILTER", detail="type"))
        for name in ("at_from", "at_to"):
            at = getattr(self, name)
            if at is not None and (at.tzinfo is None or at.utcoffset() is None):
                bad.append(Gate("INVALID_FILTER", detail=name))
        if not bad and self.at_from and self.at_to and self.at_from > self.at_to:
            bad.append(Gate("INVALID_FILTER", detail="at_from > at_to"))
        if bad:
            raise ApiError("INVALID_FILTER", gates=bad)
        return self

    def params(self) -> dict[str, Any]:
        """The query parameters; a NULL filter matches everything (see ``_WHERE``)."""
        return {"case": self.case_id, "user": self.user_id, "type": self.type,
                "from": self.at_from, "to": self.at_to}  # fmt: skip


@contextmanager
def _audit_reader(conn: psycopg.Connection[Any]) -> Iterator[None]:
    row = conn.execute("SELECT current_user").fetchone()
    assert row is not None  # noqa: S101 - always one row
    with conn.transaction():
        conn.execute(f"SET LOCAL ROLE {APPEND_ROLE}")
        try:
            yield
        finally:
            conn.execute(f"SET LOCAL ROLE {row[0]}")


# One WHERE clause for the view, its count and the CSV (FN-AUD-05).
_COUNT_SQL: Final = """
    SELECT count(*) FROM audit.audit_event e
     WHERE (%(case)s::text IS NULL OR e.case_id = %(case)s)
       AND (%(user)s::uuid IS NULL OR e.user_id = %(user)s)
       AND (%(type)s::text IS NULL OR e.type = %(type)s)
       AND (%(from)s::timestamptz IS NULL OR e.at_utc >= %(from)s)
       AND (%(to)s::timestamptz IS NULL OR e.at_utc <= %(to)s)
"""
_SELECT_SQL: Final = """
    SELECT e.seq, e.at_utc, e.type, e.user_id, e.role, e.object_type, e.object_id,
           e.object_version, e.case_id, e.ui_session_id, s.summary_before, s.summary_after,
           e.hash
      FROM audit.audit_event e LEFT JOIN audit.audit_summary s ON s.seq = e.seq
     WHERE (%(case)s::text IS NULL OR e.case_id = %(case)s)
       AND (%(user)s::uuid IS NULL OR e.user_id = %(user)s)
       AND (%(type)s::text IS NULL OR e.type = %(type)s)
       AND (%(from)s::timestamptz IS NULL OR e.at_utc >= %(from)s)
       AND (%(to)s::timestamptz IS NULL OR e.at_utc <= %(to)s)
     ORDER BY e.seq DESC LIMIT %(limit)s OFFSET %(offset)s
"""


def count_events(conn: psycopg.Connection[Any], flt: AuditFilter) -> int:
    params = flt.check().params()
    with _audit_reader(conn):
        row = conn.execute(_COUNT_SQL, params).fetchone()
    assert row is not None  # noqa: S101 - an aggregate always returns a row
    return int(row[0])


def select_events(
    conn: psycopg.Connection[Any], flt: AuditFilter, *, limit: int | None, offset: int = 0
) -> list[dict[str, Any]]:
    """Matching events, newest first; ``limit=None`` returns all of them (the CSV)."""
    params = flt.check().params()
    with _audit_reader(conn):
        rows = conn.execute(_SELECT_SQL, {**params, "limit": limit, "offset": offset}).fetchall()
    return [
        {"seq": r[0], "at_utc": r[1], "type": r[2], "user_id": str(r[3]) if r[3] else None,
         "role": r[4], "object_type": r[5], "object_id": r[6], "object_version": r[7],
         "case_id": r[8], "ui_session_id": r[9], "summary_before": r[10],
         "summary_after": r[11], "hash": r[12]}
        for r in rows
    ]  # fmt: skip


def audit_page(
    conn: psycopg.Connection[Any], flt: AuditFilter, *, page: int, page_size: int
) -> dict[str, Any]:
    if page < 1 or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError("page >= 1 and page_size 1..200")  # the route bounds them first
    items = select_events(conn, flt, limit=page_size, offset=(page - 1) * page_size)
    return {"items": items, "total": count_events(conn, flt), "page": page,
            "page_size": page_size}  # fmt: skip
