"""FN-CAS-02 List cases and show case contents (TSK-CAS-02-B; FR-004, UR-05, STK-02, FR-194;
IDR-28).

**Case list** (``list_cases``): search by case ID or clinic reference.
- ``q`` matches the start of the case ID or of the clinic reference, ignoring letter case (an
  exact value is its own prefix). ``%``, ``_`` and ``\\`` in ``q`` are literal. No ``q``: every
  case.
- Archived cases are left out unless ``include_archived``; active cases come first, then the
  newest first, then by case ID, so the order is total.
- At most ``limit`` rows (1..200).

**Case contents** (``case_contents``): every object linked to the case, one row each, with the
four fields of FS step 2: **type, version, creator, created_at (UTC)**, plus its id.
- types: ``scan``, ``prescription``, ``landmark_set``, ``frame``, ``measurement_set``,
  ``design_version``, ``approval``, ``export``. Reports join when FN-RPT adds their table. A
  design appears as its versions (it has no content of its own).
- ``version``: the object's own version where it has one (landmark set, design version
  number); 1 for the immutable records that only ever have one version.
- ``creator``: the account id and its display name; ``created_at``: when it was made (upload,
  attachment, approval time for the record kinds that carry their own column).
- order: created_at, then type, then id.

**Case header** (FS step 3): case ID, clinic reference, status and dates, the consent-reference
status (FN-CAS-04: how many references are recorded) and the real-data gate state from the
active configuration (``real_patient_data_enabled``: true, false or NOT_SET). The header shows
an unset gate as NOT_SET; it does not refuse.

Unknown case → 404 NOT_FOUND. Reads are not audited (only blob and document reads are, FN-AUD-02).
"""

from typing import Any, Final

import psycopg

from jude_api.domain.cfg.active import load_active
from jude_api.domain.cfg.schema import NOT_SET
from jude_api.platform.errors import ApiError

MAX_LIMIT: Final = 200

# type, version expression, creator column, created-at column, FROM ... WHERE (case_id = %s)
_KINDS: Final = (
    ("scan", "1", "o.uploaded_by", "o.uploaded_at",
     "geometry.scan o WHERE o.case_id = %s"),
    ("prescription", "1", "o.attached_by", "o.attached_at",
     "clinical.prescription o WHERE o.case_id = %s"),
    ("landmark_set", "o.version", "o.created_by", "o.created_at",
     "geometry.landmark_set o JOIN geometry.scan s ON s.id = o.scan_id WHERE s.case_id = %s"),
    ("frame", "1", "o.created_by", "o.created_at",
     "geometry.frame o JOIN geometry.scan s ON s.id = o.scan_id WHERE s.case_id = %s"),
    ("measurement_set", "1", "o.created_by", "o.created_at",
     "geometry.measurement_set o JOIN geometry.frame f ON f.id = o.frame_id"
     " JOIN geometry.scan s ON s.id = f.scan_id WHERE s.case_id = %s"),
    ("design_version", "o.number", "o.created_by", "o.created_at",
     "geometry.design_version o JOIN geometry.design d ON d.id = o.design_id"
     " WHERE d.case_id = %s"),
    ("approval", "1", "o.approver_id", "o.at_utc",
     "governance.approval o JOIN geometry.design_version v ON v.id = o.design_version_id"
     " JOIN geometry.design d ON d.id = v.design_id WHERE d.case_id = %s"),
    ("export", "1", "o.created_by", "o.created_at",
     "governance.export o JOIN geometry.design_version v ON v.id = o.design_version_id"
     " JOIN geometry.design d ON d.id = v.design_id WHERE d.case_id = %s"),
)  # fmt: skip
TYPES: Final = tuple(k[0] for k in _KINDS)
_CONTENTS_SQL: Final = " UNION ALL ".join(
    f"SELECT '{kind}' AS type, o.id::text AS id, {version} AS version, {by} AS created_by,"  # noqa: S608 - module constants only
    f" {at} AS created_at, {'o.original_sha' if kind == 'scan' else 'NULL::text'} AS sha256"
    f" FROM {source}"
    for kind, version, by, at, source in _KINDS
)


def _like_prefix(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


def list_cases(
    conn: psycopg.Connection[Any], *, q: str | None, include_archived: bool, limit: int
) -> list[dict[str, Any]]:
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError("limit must be 1..200")  # the route bounds it first
    pattern = _like_prefix(q) if q else None
    rows = conn.execute(
        """SELECT c.case_id, c.clinic_ref, c.status, c.created_at, c.archived_at
             FROM clinical."case" c
            WHERE (%(p)s::text IS NULL OR c.case_id ILIKE %(p)s OR c.clinic_ref ILIKE %(p)s)
              AND (%(archived)s OR c.status = 'active')
            ORDER BY (c.status = 'active') DESC, c.created_at DESC, c.case_id
            LIMIT %(limit)s""",
        {"p": pattern, "archived": include_archived, "limit": limit},
    ).fetchall()
    return [
        {"case_id": r[0], "clinic_ref": r[1], "status": r[2], "created_at": r[3],
         "archived_at": r[4]}
        for r in rows
    ]  # fmt: skip


def case_header(conn: psycopg.Connection[Any], case_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT c.case_id, c.clinic_ref, c.status, c.created_by, u.display_name, c.created_at,
                  c.archived_at, (SELECT count(*) FROM clinical.consent_ref r
                                   WHERE r.case_id = c.case_id)
             FROM clinical."case" c LEFT JOIN governance."user" u ON u.id = c.created_by
            WHERE c.case_id = %s""",
        (case_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    active = load_active(conn)
    gate: Any = NOT_SET
    if active.document is not None:
        gate = active.document["sections"].get("real_patient_data_enabled", NOT_SET)
    return {
        "case_id": row[0],
        "clinic_ref": row[1],
        "status": row[2],
        "created_by": str(row[3]),
        "created_by_name": row[4],
        "created_at": row[5],
        "archived_at": row[6],
        "consent_references": int(row[7]),
        "real_patient_data_enabled": gate,
        "config_version": active.version,
    }


def case_contents(conn: psycopg.Connection[Any], case_id: str) -> dict[str, Any]:
    header = case_header(conn, case_id)
    rows = conn.execute(
        f"""SELECT x.type, x.id, x.version, x.created_by, u.display_name, x.created_at, x.sha256
              FROM ({_CONTENTS_SQL}) x LEFT JOIN governance."user" u ON u.id = x.created_by
             ORDER BY x.created_at, x.type, x.id""",  # noqa: S608 - constant SQL, no user text
        (case_id,) * len(_KINDS),
    ).fetchall()
    return {
        "case": header,
        "objects": [
            {
                "type": r[0],
                "id": r[1],
                "version": int(r[2]),
                "created_by": str(r[3]),
                "created_by_name": r[4],
                "created_at": r[5],
                "sha256": r[6].strip() if r[6] else None,
            }
            for r in rows
        ],
    }
