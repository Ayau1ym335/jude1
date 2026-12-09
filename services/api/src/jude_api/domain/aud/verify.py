"""FN-AUD-03 Verify audit chain (TSK-AUD-03-J; SEC-03, FR-121, SEC-14; ALG-58).

Detects alteration or deletion of audit rows by recomputing the hash chain (ALG-58):
h_n = SHA-256(h_{n-1} ‖ JCS(core_n)), seq_n = seq_{n-1} + 1.

1. **Walk** the events in seq order (all of them, or the range [from_seq, to_seq]; a range
   starts from the stored hash of the row before it). For each row, in this order:
   - ``seq_gap``: its seq is not the expected one (a row was deleted);
   - ``prev_hash_mismatch``: its stored prev_hash is not the previous row's hash;
   - ``hash_mismatch``: its stored hash is not the recomputed one (the row was altered).
   The walk stops at the first broken link and reports its seq.
2. **Tail** (whole-chain runs only): the chain head must name the last row and its hash;
   otherwise ``head_mismatch`` at the seq after the last row (rows deleted from the end).
3. **Record**: one ``audit.verified`` event with {ok, checked, first_broken_seq, reason, range}.
   A broken chain is an incident (SEC-14): it is also logged at error level as
   ``audit.chain_broken`` with its reason, so monitoring raises it.

**Where it runs.** The API holds the audit roles (ADR-012); the worker and its job role have no
access to the audit schema, so the check runs in the API: on request (``POST
/api/v1/audit/verify``, the clinic admin) and nightly from a background thread of the API
(``run_nightly``). The nightly run takes a transaction-level advisory lock and skips when a
scheduled verification is younger than 24 h, so several API processes run it once. Its event has
no user (a system action).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import threading
from typing import Any, Final

import psycopg

from jude_api.domain.aud.log_view import _audit_reader
from jude_api.platform import aud
from jude_api.platform.iam import Requester

log = logging.getLogger("jude_api.audit_verify")
NIGHTLY_LOCK_KEY: Final = 0x4A5544455645524E  # "JUDEVERN": one scheduled run at a time
NIGHTLY_EVERY: Final = timedelta(hours=24)
NIGHTLY_POLL_S: Final = 3600.0


@dataclass(frozen=True)
class ChainCheck:
    ok: bool
    checked: int
    first_broken_seq: int | None
    reason: str | None
    from_seq: int | None
    to_seq: int | None

    def as_json(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked": self.checked,
            "first_broken_seq": self.first_broken_seq,
            "reason": self.reason,
            "from_seq": self.from_seq,
            "to_seq": self.to_seq,
        }


def verify_chain(
    conn: psycopg.Connection[Any], *, from_seq: int | None = None, to_seq: int | None = None
) -> ChainCheck:
    """Steps 1 and 2; reads the log through the audit role, inside the caller's transaction."""
    start = from_seq or 1
    with _audit_reader(conn):
        prev: str | None = None
        if start > 1:
            row = conn.execute(
                "SELECT hash FROM audit.audit_event WHERE seq = %s", (start - 1,)
            ).fetchone()
            prev = row[0] if row else None
        cur = conn.execute(
            "SELECT seq, type, user_id, role, object_type, object_id, object_version, case_id,"
            " at_utc, prev_hash, hash FROM audit.audit_event"
            " WHERE seq >= %s AND (%s::bigint IS NULL OR seq <= %s) ORDER BY seq",
            (start, to_seq, to_seq),
        )
        expected, checked = start, 0
        broken: tuple[int, str] | None = None
        for seq, etype, user, role, otype, oid, over, case_id, at, prev_hash, digest in cur:
            fields = {"type": etype, "user_id": user, "role": role, "object_type": otype,
                      "object_id": oid, "object_version": over, "case_id": case_id}  # fmt: skip
            if seq != expected:
                broken = (expected, "seq_gap")
            elif expected > 1 and prev_hash != prev:
                broken = (seq, "prev_hash_mismatch")
            elif aud.chain_hash(prev, aud.core(seq, fields, at)) != digest:
                broken = (seq, "hash_mismatch")
            if broken:
                break
            prev, expected, checked = digest, expected + 1, checked + 1
        if broken is None and from_seq is None and to_seq is None:
            head = conn.execute("SELECT last_seq, last_hash FROM audit.chain_head").fetchone()
            if head is not None and (head[0] != checked or head[1] != prev):
                broken = (checked + 1, "head_mismatch")
    first, reason = broken if broken else (None, None)
    return ChainCheck(broken is None, checked, first, reason, from_seq, to_seq)


def record(
    conn: psycopg.Connection[Any], who: Requester | None, check: ChainCheck, now: datetime
) -> None:
    """Step 3: the audit.verified event (no user for a scheduled run) and the incident log."""
    if not check.ok:
        log.error("audit.chain_broken", extra={"check": check.reason or "", "ok": False})
    aud.append(
        conn,
        aud.AuditEvent(
            "audit.verified",
            who.user_id if who else None,
            who.role if who else None,
            object_type="audit_chain",
            ui_session_id=who.ui_session_id if who else None,
            summary_after={**check.as_json(), "scheduled": who is None},
        ),
        now=now,
    )


def nightly_due(conn: psycopg.Connection[Any], now: datetime) -> bool:
    """Is a scheduled verification due (none in the last 24 h)? Read through the audit role."""
    with _audit_reader(conn):
        row = conn.execute(
            "SELECT max(at_utc) FROM audit.audit_event WHERE type = 'audit.verified'"
            " AND user_id IS NULL",
        ).fetchone()
    last = row[0] if row else None
    return last is None or now - last >= NIGHTLY_EVERY


def run_nightly_once(conn: psycopg.Connection[Any], now: datetime) -> ChainCheck | None:
    """One scheduler tick: verify the whole chain if due; None when not due."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (NIGHTLY_LOCK_KEY,))
        if not nightly_due(conn, now):
            return None
        check = verify_chain(conn)
        record(conn, None, check, now)
        return check


def run_nightly(
    connect: Callable[[], psycopg.Connection[Any]],
    now: Callable[[], datetime],
    stop: threading.Event,
) -> None:
    """Background thread of the API: a tick at start, then every hour; survives a lost DB."""
    while not stop.is_set():
        try:
            with connect() as conn:
                run_nightly_once(conn, now())
        except Exception:
            log.exception("audit.verify_scheduler_error")
        stop.wait(NIGHTLY_POLL_S)
