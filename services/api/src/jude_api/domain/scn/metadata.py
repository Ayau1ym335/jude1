"""FN-SCN-09 Record and lock scan metadata (TSK-SCN-09-B; DATA-01, FR-181).

The provenance of an acquisition: device, software and its version, operator, acquisition date,
cap, posture and attempts.

    GET  /api/v1/scans/{scan_id}/metadata                original, corrections, effective record
    PUT  /api/v1/scans/{scan_id}/metadata                the whole record (technician)
    POST /api/v1/scans/{scan_id}/metadata-corrections    {field, value, reason} (technician)

**Values.** Every field is required, as a value or the explicit string ``"unknown"``; nothing is
left empty (DATA-01). Text fields are trimmed, must not be blank and hold at most
``TEXT_MAX`` characters (422 FIELD_TOO_LONG); the acquisition date is an ISO date; attempts is
an integer >= 1. 'unknown' is stored explicitly (``unknown_fields``, migration 0018).

**Record** (PUT): the scan exists (404) and its case is writable (409 CASE_ARCHIVED /
CASE_INTEGRITY_HOLD). Once the scan has a measurement set the record is locked: 409
METADATA_LOCKED (FR-181). Otherwise the record is created or replaced and
``scan.metadata_changed`` emitted with the names of the fields that changed; an identical
record is no change (no event).

**Correct** (POST, once locked): one field at a time, with a reason (required, at most
``REASON_MAX`` characters). The original record is kept; the correction is stored with the
value before and after and linked to it, and the effective record applies the corrections in
order. Before the lock there is nothing to correct: the record is edited with PUT (409
ILLEGAL_STATE). A correction to the value already in effect is no change.

Audit summaries name fields only, never values or reasons: the operator field and free text
may identify people.
"""

from datetime import date, datetime
from typing import Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

UNKNOWN: Final = "unknown"
TEXT_FIELDS: Final = ("device", "software", "software_version", "operator", "cap", "posture")
FIELDS: Final = ("device", "software", "software_version", "operator", "acquisition_date", "cap",
                 "posture", "attempts")  # fmt: skip
TEXT_MAX: Final = 200
REASON_MAX: Final = 500
Field_ = Literal["device", "software", "software_version", "operator", "acquisition_date", "cap",
                 "posture", "attempts"]  # fmt: skip

_COLUMNS = ", ".join(FIELDS)
_SCAN = "SELECT case_id FROM geometry.scan WHERE id = %s"
_SCAN_FOR_UPDATE = "SELECT case_id FROM geometry.scan WHERE id = %s FOR UPDATE"


def _invalid(path: str) -> ApiError:
    return ApiError("REQUEST_INVALID", gates=[Gate("REQUEST_INVALID", detail=path)])


def normalise(field: str, raw: Any, path: str) -> Any:
    """The value to store (None for 'unknown'), or 422 naming ``path``."""
    if raw == UNKNOWN:
        return None
    if field in TEXT_FIELDS:
        if not isinstance(raw, str) or not raw.strip():
            raise _invalid(path)
        text = raw.strip()
        if len(text) > TEXT_MAX:
            raise ApiError("FIELD_TOO_LONG", gates=[Gate("FIELD_TOO_LONG", detail=path)])
        return text
    if field == "attempts":
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
            raise _invalid(path)
        return raw
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str) and len(raw) == 10:  # YYYY-MM-DD only
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    raise _invalid(path)


def as_json(value: Any) -> Any:
    """Stored value -> API value: 'unknown' for NULL, ISO for dates."""
    if value is None:
        return UNKNOWN
    return value.isoformat() if isinstance(value, date) else value


def _scan_case(conn: psycopg.Connection[Any], scan_id: uuid.UUID, *, lock: bool = False) -> str:
    sql = _SCAN_FOR_UPDATE if lock else _SCAN
    row = conn.execute(sql, (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return str(row[0])


def is_locked(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> bool:
    """FR-181: locked once the scan has a measurement set (or the record says so)."""
    row = conn.execute(
        """SELECT coalesce((SELECT locked FROM clinical.scan_metadata WHERE scan_id = %s), false)
                  OR EXISTS (SELECT 1 FROM geometry.measurement_set m
                               JOIN geometry.frame f ON f.id = m.frame_id
                              WHERE f.scan_id = %s)""",
        (scan_id, scan_id),
    ).fetchone()
    return bool(row and row[0])


def _original(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> Any:
    return conn.execute(
        f"SELECT {_COLUMNS}, updated_by, updated_at FROM clinical.scan_metadata"  # noqa: S608 - constant column list
        " WHERE scan_id = %s",
        (scan_id,),
    ).fetchone()


def metadata_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    case_id = _scan_case(conn, scan_id)
    row = _original(conn, scan_id)
    original = None if row is None else {f: as_json(row[i]) for i, f in enumerate(FIELDS)}
    corrections = [
        {"seq": r[0], "field": r[1], "value_before": r[2], "value_after": r[3], "reason": r[4],
         "corrected_by": str(r[5]), "corrected_at": r[6]}
        for r in conn.execute(
            """SELECT seq, field, value_before, value_after, reason, corrected_by, corrected_at
                 FROM clinical.scan_metadata_correction WHERE scan_id = %s ORDER BY seq""",
            (scan_id,),
        ).fetchall()
    ]  # fmt: skip
    effective = None if original is None else dict(original)
    for c in corrections:
        assert effective is not None  # noqa: S101 - corrections link to the record (FK)
        effective[c["field"]] = c["value_after"]
    return {"scan_id": str(scan_id), "case_id": case_id, "recorded": row is not None,
            "locked": is_locked(conn, scan_id), "original": original,
            "corrections": corrections, "effective": effective,
            "recorded_by": str(row[len(FIELDS)]) if row else None,
            "recorded_at": row[len(FIELDS) + 1] if row else None}  # fmt: skip


def put_metadata(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID,
    values: dict[str, Any], *, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    case_id = _scan_case(conn, scan_id, lock=True)
    ensure_case_writable(conn, case_id)
    if is_locked(conn, scan_id):
        raise ApiError("METADATA_LOCKED", gates=[Gate("METADATA_LOCKED", detail=str(scan_id))])
    stored = {f: normalise(f, values.get(f), f"/{f}") for f in FIELDS}
    unknown = [f for f in FIELDS if stored[f] is None]
    before = _original(conn, scan_id)
    changed = [f for i, f in enumerate(FIELDS) if before is None or before[i] != stored[f]]
    if not changed:
        return metadata_view(conn, scan_id)  # the same record again: no change, no event
    params = [stored[f] for f in FIELDS]
    conn.execute(
        f"""
        INSERT INTO clinical.scan_metadata (scan_id, {_COLUMNS}, acquisition_date_unknown,
                                            unknown_fields, locked, updated_by, updated_at)
        VALUES (%s, {", ".join(["%s"] * len(FIELDS))}, %s, %s, false, %s, %s)
        ON CONFLICT (scan_id) DO UPDATE SET
          {", ".join(f"{f} = EXCLUDED.{f}" for f in FIELDS)},
          acquisition_date_unknown = EXCLUDED.acquisition_date_unknown,
          unknown_fields = EXCLUDED.unknown_fields, updated_by = EXCLUDED.updated_by,
          updated_at = EXCLUDED.updated_at
        """,  # noqa: S608 - constant column list
        (scan_id, *params, "acquisition_date" in unknown, unknown, who.user_id, now),
    )
    _event(conn, who, scan_id, case_id, now,
           {"kind": "recorded" if before is None else "replaced", "fields": changed})  # fmt: skip
    return metadata_view(conn, scan_id)


def correct_metadata(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, field: str, value: Any,
    reason: str, *, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    if field not in FIELDS:  # the request model allows only the eight
        raise _invalid("/field")
    case_id = _scan_case(conn, scan_id, lock=True)
    ensure_case_writable(conn, case_id)
    view = metadata_view(conn, scan_id)
    if not view["recorded"]:
        raise ApiError("ILLEGAL_STATE", gates=[Gate("ILLEGAL_STATE", detail="no metadata")])
    if not view["locked"]:
        raise ApiError("ILLEGAL_STATE", gates=[Gate("ILLEGAL_STATE", detail="not locked")])
    after = as_json(normalise(field, value, "/value"))
    text = reason.strip()
    if not text:
        raise _invalid("/reason")
    if len(text) > REASON_MAX:
        raise ApiError("FIELD_TOO_LONG", gates=[Gate("FIELD_TOO_LONG", detail="/reason")])
    before = view["effective"][field]
    if before == after:
        return view  # the value already in effect: no change
    seq = len(view["corrections"]) + 1
    conn.execute(
        """INSERT INTO clinical.scan_metadata_correction (scan_id, seq, field, value_before,
               value_after, reason, corrected_by, corrected_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (scan_id, seq, field, Jsonb(before), Jsonb(after), text, who.user_id, now),
    )
    _event(conn, who, scan_id, case_id, now, {"kind": "correction", "fields": [field], "seq": seq})
    return metadata_view(conn, scan_id)


def _event(conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, case_id: str,
           now: datetime, summary: dict[str, Any]) -> None:  # fmt: skip
    aud.append(conn, aud.AuditEvent("scan.metadata_changed", who.user_id, who.role,
                                    object_type="scan", object_id=str(scan_id), case_id=case_id,
                                    ui_session_id=who.ui_session_id, summary_after=summary),
               now=now)  # fmt: skip


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)
ScanId = Annotated[uuid.UUID, Path()]
Unknown = Literal["unknown"]
Text = Annotated[str, Field(min_length=1, description=f"At most {TEXT_MAX} characters")]
Attempts = Annotated[int, Field(ge=1, strict=True)]


class MetadataValues(BaseModel):
    """Every field, as a value or "unknown"."""

    model_config = ConfigDict(extra="forbid")
    device: Text | Unknown
    software: Text | Unknown
    software_version: Text | Unknown
    operator: Text | Unknown
    acquisition_date: date | Unknown
    cap: Text | Unknown
    posture: Text | Unknown
    attempts: Attempts | Unknown


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int
    field: Field_
    value_before: Any
    value_after: Any
    reason: str
    corrected_by: str
    corrected_at: datetime


class ScanMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    recorded: bool
    locked: bool = Field(description="A measurement set exists: changes are corrections")
    original: MetadataValues | None
    corrections: list[Correction]
    effective: MetadataValues | None = Field(description="Original with corrections applied")
    recorded_by: str | None
    recorded_at: datetime | None


class CorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: Field_
    value: str | int = Field(description='The corrected value, or "unknown"')
    reason: str = Field(min_length=1, description=f"At most {REASON_MAX} characters")


@router.get("/{scan_id}/metadata", response_model=ScanMetadata,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_metadata(
    scan_id: ScanId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = metadata_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view


_WRITE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **IDEMPOTENT_RESPONSES,
    404: {"model": ErrorResponse, "description": "No such scan"},
    409: {"model": ErrorResponse,
          "description": "METADATA_LOCKED, ILLEGAL_STATE, CASE_ARCHIVED, CASE_INTEGRITY_HOLD"},
    422: {"model": ErrorResponse, "description": "REQUEST_INVALID, FIELD_TOO_LONG"},
}  # fmt: skip


@router.put("/{scan_id}/metadata", response_model=ScanMetadata, responses=_WRITE_RESPONSES)
def put_scan_metadata(
    scan_id: ScanId,
    body: MetadataValues,
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-09"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    values = body.model_dump()
    return idem.run(conn, lambda: put_metadata(conn, who, scan_id, values, now=now()),
                    response_model=ScanMetadata)  # fmt: skip


@router.post("/{scan_id}/metadata-corrections", response_model=ScanMetadata,
             responses=_WRITE_RESPONSES)  # fmt: skip
def post_correction(
    scan_id: ScanId,
    body: CorrectionRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-09"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    return idem.run(conn, lambda: correct_metadata(conn, who, scan_id, body.field, body.value,
                                                   body.reason, now=now()),
                    response_model=ScanMetadata)  # fmt: skip
