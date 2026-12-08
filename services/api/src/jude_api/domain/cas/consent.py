"""FN-CAS-04 Record consent reference (TSK-CAS-04-B; SEC-12, DATA-14).

The consent document stays outside Jude; Jude keeps its reference, so that no scan is uploaded
without evidence of the lawful basis (SEC-12).

**Record** (``record_consent``; clinic admin, case active):
1. ``scopes`` must be a non-empty subset of {care, internal_qa, model_development,
   external_sharing}, each named once, else 422 INVALID_SCOPE (one gate per offending entry).
   They are stored in that enumeration order.
2. A new version is stored (1, 2, ...; the history is kept) and ``case.consent_ref_set`` is
   emitted with the version, scopes and date. The document ID stays out of the audit event: it
   names an outside document, and the append-only log could not erase it with its case.

**Upload gate** (``ensure_consent_for_upload``, FN-SCN-01 step 1 after CASE_ARCHIVED): the
case's current (highest) version must include ``care``; otherwise 409 CONSENT_REF_MISSING (no
reference at all, or a reference that does not cover care).
"""

from datetime import date, datetime
from typing import Any, Final

import psycopg

from jude_api.platform import aud
from jude_api.platform.authz import ensure_case_writable
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester

SCOPES: Final = ("care", "internal_qa", "model_development", "external_sharing")
UPLOAD_SCOPE: Final = "care"
DOCUMENT_ID_MAX: Final = 64


def check_scopes(scopes: list[Any]) -> list[str]:
    """The scopes in enumeration order, or 422 INVALID_SCOPE naming each bad entry."""
    if not scopes:
        raise ApiError("INVALID_SCOPE", gates=[Gate("INVALID_SCOPE", detail="/scopes")])
    bad = [
        Gate("INVALID_SCOPE", detail=f"/scopes/{i}")
        for i, s in enumerate(scopes)
        if s not in SCOPES or scopes.index(s) != i  # unknown, or named twice
    ]
    if bad:
        raise ApiError("INVALID_SCOPE", gates=bad)
    return [s for s in SCOPES if s in scopes]


def _exists(conn: psycopg.Connection[Any], case_id: str) -> None:
    if (
        conn.execute('SELECT 1 FROM clinical."case" WHERE case_id = %s', (case_id,)).fetchone()
        is None
    ):
        raise ApiError("NOT_FOUND")


def _row(r: tuple[Any, ...]) -> dict[str, Any]:
    return {"version": r[0], "document_id": r[1], "document_date": r[2], "scopes": list(r[3]),
            "upload_eligible": UPLOAD_SCOPE in r[3], "created_by": str(r[4]),
            "created_at": r[5]}  # fmt: skip


_COLUMNS: Final = "version, reference, document_date, scopes, created_by, created_at"


def record_consent(
    conn: psycopg.Connection[Any],
    who: Requester,
    case_id: str,
    *,
    document_id: str,
    document_date: date,
    scopes: list[Any],
    now: datetime,
) -> dict[str, Any]:
    _exists(conn, case_id)
    ensure_case_writable(conn, case_id)  # 409 CASE_ARCHIVED / CASE_INTEGRITY_HOLD
    ordered = check_scopes(scopes)
    conn.execute('SELECT 1 FROM clinical."case" WHERE case_id = %s FOR UPDATE', (case_id,))
    row = conn.execute(
        f"""
        INSERT INTO clinical.consent_ref (case_id, version, reference, document_date, scopes,
                                          created_by, created_at)
        SELECT %s, coalesce(max(version), 0) + 1, %s, %s, %s, %s, %s
          FROM clinical.consent_ref WHERE case_id = %s
        RETURNING {_COLUMNS}
        """,  # noqa: S608 - constant column list
        (case_id, document_id, document_date, ordered, who.user_id, now, case_id),
    ).fetchone()
    assert row is not None  # noqa: S101 - INSERT ... RETURNING
    out = _row(tuple(row))
    aud.append(
        conn,
        aud.AuditEvent(
            "case.consent_ref_set",
            who.user_id,
            who.role,
            object_type="consent_ref",
            object_id=case_id,
            object_version=out["version"],
            case_id=case_id,
            ui_session_id=who.ui_session_id,
            summary_after={
                "version": out["version"],
                "scopes": ordered,
                "document_date": document_date.isoformat(),
            },
        ),
        now=now,
    )
    return out


def consent_history(conn: psycopg.Connection[Any], case_id: str) -> dict[str, Any]:
    """The current reference (or None) and every version, newest first."""
    _exists(conn, case_id)
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM clinical.consent_ref WHERE case_id = %s ORDER BY version DESC",  # noqa: S608 - constant column list
        (case_id,),
    ).fetchall()
    versions = [_row(tuple(r)) for r in rows]
    return {"case_id": case_id, "current": versions[0] if versions else None,
            "versions": versions}  # fmt: skip


def ensure_consent_for_upload(conn: psycopg.Connection[Any], case_id: str) -> int:
    """FN-SCN-01 gate: the current reference covers care; returns its version."""
    row = conn.execute(
        "SELECT version, scopes FROM clinical.consent_ref WHERE case_id = %s"
        " ORDER BY version DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if row is None or UPLOAD_SCOPE not in row[1]:
        detail = "none" if row is None else f"version {row[0]} without care"
        raise ApiError("CONSENT_REF_MISSING", gates=[Gate("CONSENT_REF_MISSING", detail=detail)])
    return int(row[0])
