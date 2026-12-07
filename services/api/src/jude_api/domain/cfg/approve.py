"""FN-CFG-03 Approve controlled configuration change, optional second person (TSK-CFG-03-B;
FR-141, DEC-020).

Used only for versions that FN-CFG-02 stored as ``pending_approval`` (a controlled change while
second_person_config_approval = true). Another technician decides:

1. **Self-approval** (caller = publisher) -> 403 SELF_APPROVAL_FORBIDDEN and a
   ``config.approval_refused`` event with cause ``self_approval``. The event is committed in
   its own transaction before the refusal (``check_not_author``), like ``authz.denied``.
2. **Approve** -> the version becomes active and the previous active one ``superseded``; then
   FN-CFG-02 step 5 runs (approvals under older versions get ``reapproval_required``). Event
   ``config.approved``. The version's ``base_version`` must still be the active one: if another
   version became active since, the pending document no longer contains its changes, so the
   answer is 409 VERSION_CONFLICT and the technician publishes again.
3. **Refuse** -> state ``refused``, with the reviewer's reason; nothing else changes. The
   function names no event for this, so the catalogued ``config.approval_refused`` is used with
   cause ``declined``.

Not pending -> 409 NOT_PENDING. Unknown version -> 404 NOT_FOUND.
"""

from datetime import datetime
from typing import Any, Final, Literal

import psycopg

from jude_api.domain.cfg.publish import flag_reapprovals
from jude_api.platform import aud
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester

PENDING: Final = "pending_approval"
Decision = Literal["approve", "refuse"]


def _event(who: Requester, kind: str, version: int, summary: dict[str, Any]) -> aud.AuditEvent:
    return aud.AuditEvent(
        kind,
        who.user_id,
        who.role,
        object_type="config_version",
        object_id=str(version),
        object_version=version,
        ui_session_id=who.ui_session_id,
        summary_before={"state": PENDING},
        summary_after=summary,
    )


def check_not_author(
    conn: psycopg.Connection[Any], who: Requester, version: int, *, now: datetime
) -> None:
    """Step 1, before the decision's transaction, so the refusal event is kept."""
    with conn.transaction():
        row = conn.execute(
            "SELECT published_by, state FROM governance.config_version WHERE version = %s",
            (version,),
        ).fetchone()
        if row is None:
            raise ApiError("NOT_FOUND")
        author, state = row
        if author != who.user_id:
            return
        event = _event(
            who, "config.approval_refused", version, {"cause": "self_approval", "state": state}
        )
        aud.append(conn, event, now=now)
    raise ApiError("SELF_APPROVAL_FORBIDDEN")


def decide(
    conn: psycopg.Connection[Any],
    who: Requester,
    version: int,
    *,
    decision: Decision,
    reason: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Steps 2 and 3, inside the request transaction (run by the idempotency wrapper)."""
    conn.execute("LOCK TABLE governance.config_version IN SHARE ROW EXCLUSIVE MODE")
    row = conn.execute(
        "SELECT published_by, state, base_version, diff_sha FROM governance.config_version"
        " WHERE version = %s",
        (version,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    author, state, base_version, sha = row
    if author == who.user_id:  # check_not_author ran first; this keeps decide() safe alone
        raise ApiError("SELF_APPROVAL_FORBIDDEN")
    if state != PENDING:
        raise ApiError("NOT_PENDING")

    flagged = 0
    if decision == "approve":
        active = conn.execute(
            "SELECT version FROM governance.config_version WHERE state = 'active'"
        ).fetchone()
        if (active[0] if active else None) != base_version:
            raise ApiError("VERSION_CONFLICT")  # another version became active since
        if active is not None:
            conn.execute(
                "UPDATE governance.config_version SET state = 'superseded' WHERE version = %s",
                (active[0],),
            )
        new_state = "active"
    else:
        new_state = "refused"
    conn.execute(
        """
        UPDATE governance.config_version
           SET state = %s, decided_by = %s, decided_at = %s, decision_reason = %s
         WHERE version = %s
        """,
        (new_state, who.user_id, now, reason, version),
    )
    if new_state == "active":
        flagged = flag_reapprovals(conn, version)  # FN-CFG-02 step 5

    summary: dict[str, Any] = {
        "version": version,
        "state": new_state,
        "diff_sha": sha,
        "reapproval_flagged": flagged,
    }
    if new_state == "active":
        aud.append(conn, _event(who, "config.approved", version, summary), now=now)
    else:  # the reason text stays in the version row; the event carries no free text
        event = _event(who, "config.approval_refused", version, {**summary, "cause": "declined"})
        aud.append(conn, event, now=now)
    return summary
