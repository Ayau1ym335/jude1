"""FN-AUD-05 Export audit log as CSV (TSK-AUD-05-B; FR-122, INT-07, SEC-15).

The clinic admin takes the log outside the application:

    GET /api/v1/audit.csv?case_id=&user_id=&type=&at_from=&at_to=   (same filters as FN-AUD-04)

1. **Rows**: ``log_view.select_events`` with the view's filter and no limit, the very query
   whose count is the view's ``total`` (FN-AUD-04), so the file's row count equals the view
   count. Newest first, like the view. They are read before the export event is written, so
   the file does not contain its own ``audit.exported``.
2. **File**: RFC 4180 (comma, CRLF, double quotes where needed), UTF-8 with a byte-order
   mark so spreadsheet software shows Cyrillic correctly; parsers read it as ``utf-8-sig``.
   Header: seq, at_utc, type, user_id, role, object_type, object_id, object_version, summary,
   hash. ``at_utc`` is ISO 8601 with ``Z`` (FN-UIX-06 export form); ``summary`` is the
   before/after summary as compact JSON with its non-ASCII text kept.
3. **Logged**: ``audit.exported`` (FN-AUD-02, ``logged_download``) is committed before a byte
   of the file is sent; if it cannot be written the answer is 503 AUDIT_UNAVAILABLE and no
   data leaves. The event names the filter, never row content.

Refusals: 422 INVALID_FILTER as in the view; 403 for a technician.
"""

import csv
from datetime import datetime
import io
import json
from typing import Annotated, Any, Final
import uuid

from fastapi import APIRouter, Depends, Query, Response
import psycopg

from jude_api.domain.aud.log_view import AuditFilter, select_events
from jude_api.platform.aud import utc_text
from jude_api.platform.aud_read import ReadKind, logged_download
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import Db, Requester
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

HEADER: Final = ("seq", "at_utc", "type", "user_id", "role", "object_type", "object_id",
                 "object_version", "summary", "hash")  # fmt: skip
BOM: Final = "﻿"
MEDIA_TYPE: Final = "text/csv; charset=utf-8"

router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)


def _cell(value: Any) -> str:
    return "" if value is None else str(value)


def render_csv(rows: list[dict[str, Any]]) -> bytes:
    """RFC 4180 CSV of audit rows, UTF-8 with BOM."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(HEADER)
    for r in rows:
        summary = {"before": r["summary_before"], "after": r["summary_after"]}
        writer.writerow([
            r["seq"], utc_text(r["at_utc"]), r["type"], _cell(r["user_id"]), _cell(r["role"]),
            _cell(r["object_type"]), _cell(r["object_id"]), _cell(r["object_version"]),
            json.dumps(summary, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
            r["hash"],
        ])  # fmt: skip
    return (BOM + out.getvalue()).encode("utf-8")


def filter_label(flt: AuditFilter) -> str:
    """The filter as the read event's object id: names and times only, never row content."""
    parts = {"case_id": flt.case_id, "user_id": str(flt.user_id) if flt.user_id else None,
             "type": flt.type, "at_from": utc_text(flt.at_from) if flt.at_from else None,
             "at_to": utc_text(flt.at_to) if flt.at_to else None}  # fmt: skip
    return json.dumps({k: v for k, v in parts.items() if v is not None}, sort_keys=True,
                      separators=(",", ":")) or "{}"  # fmt: skip


def export_csv(conn: psycopg.Connection[Any], who: Requester, flt: AuditFilter) -> Response:
    rows = select_events(conn, flt.check(), limit=None)
    return logged_download(conn, who, ReadKind.AUDIT_CSV, case_id=flt.case_id,
                           object_id=filter_label(flt), content=render_csv(rows),
                           media_type=MEDIA_TYPE, filename="audit_log.csv")  # fmt: skip


@router.get(
    "/audit.csv",
    response_class=Response,
    responses={
        200: {"content": {"text/csv": {}}, "description": "The filtered log, UTF-8 CSV"},
        422: {"model": ErrorResponse, "description": "INVALID_FILTER"},
        503: {"model": ErrorResponse, "description": "AUDIT_UNAVAILABLE"},
    },
)
def audit_csv(
    who: Annotated[Requester, Depends(ActionCheck("FN-AUD-05"))],
    conn: Db,
    case_id: Annotated[str | None, Query(pattern=r"^J-[0-9A-HJKMNP-TV-Z]{8}$")] = None,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
    type: Annotated[str | None, Query(max_length=64, description="Event type")] = None,
    at_from: Annotated[datetime | None, Query(description="UTC, inclusive")] = None,
    at_to: Annotated[datetime | None, Query(description="UTC, inclusive")] = None,
) -> Response:
    flt = AuditFilter(case_id=case_id, user_id=user_id, type=type, at_from=at_from, at_to=at_to)
    return export_csv(conn, who, flt)
