"""FN-CAS-01 Create case (TSK-CAS-01-B; FR-001, FR-002, DATA-10, SEC-18).

A case is pseudonymous. It has a system ID and, optionally, the clinic's own free-text reference
(at most 64 characters). There are no structured identity fields (DATA-10): no name, IIN,
address, phone or date of birth, and the schema test keeps it that way.

1. **ID:** a 40-bit random number encoded as 8 Crockford base32 characters with the prefix
   ``J-`` (32^8 ≈ 1.1·10^12 IDs). A collision with an existing case is caught by the primary
   key and retried with a new number.
2. **Duplicate reference:** if an active case already has the same clinic_ref, the case is
   still created and the answer carries the warning DUPLICATE_CLINIC_REF.
3. **Record:** {case_id, clinic_ref, status = active, created_by, created_at} and the audit
   event ``case.created``. The event does not carry the clinic_ref: the audit log is
   append-only, and a free-text reference may have to be erased with its case (FN-CAS-08).

Errors: clinic_ref over 64 characters -> 422 FIELD_TOO_LONG.
"""

from collections.abc import Callable
from datetime import datetime
import secrets
from typing import Any, Final

import psycopg

from jude_api.platform import aud
from jude_api.platform.errors import ApiError, Gate, warning_body
from jude_api.platform.iam import Requester

CROCKFORD: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # no I, L, O, U
ID_BITS: Final = 40
CLINIC_REF_MAX: Final = 64
ATTEMPTS: Final = 8  # a second collision in a row is already ~1e-12 per case


def encode_case_id(number: int) -> str:
    """``J-`` + the 40-bit ``number`` as 8 Crockford base32 characters, most significant first."""
    if not 0 <= number < 1 << ID_BITS:
        raise ValueError("a case number has 40 bits")
    chars = [CROCKFORD[(number >> shift) & 31] for shift in range(ID_BITS - 5, -1, -5)]
    return "J-" + "".join(chars)


def new_case_id() -> str:
    return encode_case_id(secrets.randbits(ID_BITS))


def check_clinic_ref(clinic_ref: str | None) -> str | None:
    """The reference as stored: None when absent or blank; refused when over 64 characters."""
    if clinic_ref is None or not clinic_ref.strip():
        return None
    if len(clinic_ref) > CLINIC_REF_MAX:
        raise ApiError("FIELD_TOO_LONG", gates=[Gate("FIELD_TOO_LONG", detail="/clinic_ref")])
    return clinic_ref


def create_case(
    conn: psycopg.Connection[Any],
    who: Requester,
    *,
    clinic_ref: str | None,
    now: datetime,
    new_id: Callable[[], str] = new_case_id,
) -> dict[str, Any]:
    ref = check_clinic_ref(clinic_ref)
    duplicate = ref is not None and (
        conn.execute(
            """SELECT 1 FROM clinical."case" WHERE clinic_ref = %s AND status = 'active'""",
            (ref,),
        ).fetchone()
        is not None
    )
    row = None
    for _ in range(ATTEMPTS):
        row = conn.execute(
            """
            INSERT INTO clinical."case" (case_id, clinic_ref, status, created_by, created_at)
            VALUES (%s, %s, 'active', %s, %s)
            ON CONFLICT (case_id) DO NOTHING
            RETURNING case_id, created_at
            """,
            (new_id(), ref, who.user_id, now),
        ).fetchone()
        if row is not None:
            break
    if row is None:  # eight collisions in a row: the generator is broken, not the user's input
        raise RuntimeError("could not allocate a case ID")
    case_id, created_at = row
    aud.append(
        conn,
        aud.AuditEvent(
            "case.created",
            who.user_id,
            who.role,
            object_type="case",
            object_id=case_id,
            case_id=case_id,
            ui_session_id=who.ui_session_id,
            summary_after={"status": "active", "clinic_ref_set": ref is not None},
        ),
        now=now,
    )
    return {
        "case_id": case_id,
        "clinic_ref": ref,
        "status": "active",
        "created_at": created_at,
        "warnings": [warning_body("DUPLICATE_CLINIC_REF")] if duplicate else [],
    }
