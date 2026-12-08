"""FN-CAS-03 Archive case (TSK-CAS-03-B; FR-003).

Deletion does not exist: a case and every object linked to it are archived instead, and stay
retrievable (case list with ``include_archived``, case contents). Archiving is case-wide: every
mutating route on an object of the case refuses it afterwards (409 CASE_ARCHIVED, through
``authz.ensure_case_writable``). The FS input "case_id or object id" has no object-level flag in
the schema; an object is archived with its case.

1. **In use** -> 409 ACTIVE_APPROVAL_IN_USE, with one gate per reason:
   - an approval of one of the case's design versions without a released export (work still
     on its way to manufacturing). An approval flagged ``reapproval_required`` does not count:
     it can never be exported, and a new approval replaces it (FN-REV-04, FR-141);
   - a job of the case that is queued or running.
2. **Archive:** status ``archived`` with archived_by / archived_at, and the ``case.archived``
   event. An archived case cannot be archived again (409 CASE_ARCHIVED). A case under an
   integrity hold may be archived: that only makes it more read-only.

Unknown case -> 404 NOT_FOUND. There is no un-archive in the MVP.
"""

from datetime import datetime
from typing import Any

import psycopg

from jude_api.platform import aud
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester


def archive_case(
    conn: psycopg.Connection[Any], who: Requester, case_id: str, *, now: datetime
) -> dict[str, Any]:
    row = conn.execute(
        'SELECT status FROM clinical."case" WHERE case_id = %s FOR UPDATE', (case_id,)
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    if row[0] == "archived":
        raise ApiError("CASE_ARCHIVED")

    gates = []
    pending = conn.execute(
        """
        SELECT count(*) FROM governance.approval a
          JOIN geometry.design_version v ON v.id = a.design_version_id
          JOIN geometry.design d ON d.id = v.design_id
         WHERE d.case_id = %s AND NOT a.reapproval_required
           AND NOT EXISTS (SELECT 1 FROM governance.export e
                            WHERE e.approval_id = a.id AND e.released)
        """,
        (case_id,),
    ).fetchone()
    if pending and pending[0]:
        gates.append(
            Gate("ACTIVE_APPROVAL_IN_USE", detail=f"{pending[0]} approval(s) not exported")
        )
    jobs = conn.execute(
        "SELECT count(*) FROM ops.job WHERE case_id = %s AND status IN ('queued', 'running')",
        (case_id,),
    ).fetchone()
    if jobs and jobs[0]:
        gates.append(Gate("ACTIVE_APPROVAL_IN_USE", detail=f"{jobs[0]} job(s) active"))
    if gates:
        raise ApiError("ACTIVE_APPROVAL_IN_USE", gates=gates)

    conn.execute(
        """UPDATE clinical."case" SET status = 'archived', archived_by = %s, archived_at = %s
            WHERE case_id = %s""",
        (who.user_id, now, case_id),
    )
    aud.append(
        conn,
        aud.AuditEvent(
            "case.archived",
            who.user_id,
            who.role,
            object_type="case",
            object_id=case_id,
            case_id=case_id,
            ui_session_id=who.ui_session_id,
            summary_before={"status": "active"},
            summary_after={"status": "archived"},
        ),
        now=now,
    )
    return {"case_id": case_id, "status": "archived", "archived_at": now}
