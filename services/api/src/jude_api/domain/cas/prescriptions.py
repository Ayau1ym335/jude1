"""FN-CAS-06 Attach prescription document (TSK-CAS-06-B; FR-164, DATA-10, SEC-18, SEC-13; IDR-29).

Binds the helmet work of a case to the physician's prescription file (DEC-022). The file is
stored unmodified, content-addressed by SHA-256, and never parsed into fields (DATA-10).

1. **Gates, in this order** (``check_gates``), before a byte of the body is read and again in
   the transaction, as for a scan upload (FN-SCN-01): 409 CASE_ARCHIVED / CASE_INTEGRITY_HOLD,
   409 CONSENT_REF_MISSING (the current consent reference must cover care), and the real-data
   gate (FN-CFG-08: 409 REAL_DATA_DISABLED or CONFIG_NOT_SET; a test environment holds
   synthetic documents only and passes).
2. **Size**: at most ``MAX_BYTES`` (IDR-29: 20 MB, provisional product limit, here
   20 MiB = 20 971 520 bytes) -> 413 FILE_TOO_LARGE, refused from the declared Content-Length
   and while streaming. An empty body -> 422 FILE_EMPTY.
3. **Type by signature**, never by name: ``%PDF-`` PDF, ``FF D8 FF`` JPEG, ``89 50 4E 47``
   PNG; anything else -> 415 UNSUPPORTED_TYPE.
4. **Store and record** (one transaction): the bytes into the blob store (FN-BLB-01); a
   prescription {id, file_name, sha256, mime, size, label, attached_by, attached_at}; its
   ``prescription_file`` artifact (bucket ``prescriptions``, DS-19); the
   ``case.prescription_attached`` event. Nothing is extracted from the content.

Technicians and clinic admins attach (IDR-29 names the technician; the product owner extended
it to both roles on 2026-12-09). Viewing and downloading the file is FN-CAS-07.

**Gate** ``ensure_prescription_attached``: approval (FN-REV) refuses a case without any
prescription with 409 PRESCRIPTION_MISSING.

The file name and label are kept for display; they stay out of the audit event and the logs.

FN-CAS-07 View or download prescription document (TSK-CAS-07-B; FR-164, SEC-15, SEC-16):

    GET /api/v1/prescriptions/{prescription_id}/file?disposition=attachment|inline

1. **Authorise**: the FN-CAS-07 action (technician, clinic admin; IDR-29) and the case scope
   (FN-IAM-04): otherwise 403.
2. **Read** through the blob store, which re-hashes the bytes (FN-BLB-01): a missing or
   corrupted file is an integrity incident (500 BLOB_MISSING, the linked cases on hold,
   FN-BLB-02).
3. **Log** each view or download (FN-AUD-02, ``prescription.read``), committed before a byte is
   sent.
4. **Name**: ``J-xxxxxxxx_prescription_<n>.<ext>``, never the uploaded name (SEC-16); ``n`` is
   the prescription's position in its case (attachment order, 1-based), ``ext`` pdf, jpg or
   png from the detected type. ``disposition=inline`` lets the browser show it (view);
   ``attachment`` (the default) saves it (download). The SHA-256 is in the ETag.
"""

from datetime import datetime
from typing import IO, Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path, Query, Response
import psycopg

from jude_api.domain.cas.consent import ensure_consent_for_upload
from jude_api.domain.cfg.active import load_active
from jude_api.domain.cfg.privacy_gate import ensure_real_data_allowed
from jude_api.platform import aud
from jude_api.platform.aud_read import ReadKind, logged_download
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.blb import (
    BlobIntegrityError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreUnavailableError,
    blob_store,
    put_blob,
)
from jude_api.platform.blb_routes import hold_cases, linked_cases
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

MAX_BYTES: Final = 20 * 1024 * 1024  # IDR-29 (provisional): 20 MB
FILE_NAME_MAX: Final = 255
LABEL_MAX: Final = 120
SIGNATURES: Final = ((b"%PDF-", "application/pdf"), (b"\xff\xd8\xff", "image/jpeg"),
                     (b"\x89PNG", "image/png"))  # fmt: skip
SNIFF: Final = max(len(s) for s, _ in SIGNATURES)
EXTENSIONS: Final = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}

_COLUMNS = "id, file_name, file_sha, mime, size_bytes, label, attached_by, attached_at"


def detect_type(head: bytes) -> str:
    """The MIME type from the leading bytes, or 415 UNSUPPORTED_TYPE."""
    for signature, mime in SIGNATURES:
        if head.startswith(signature):
            return mime
    raise ApiError("UNSUPPORTED_TYPE")


def check_gates(conn: psycopg.Connection[Any], case_id: str, environment: str) -> None:
    """Step 1, in order."""
    ensure_case_writable(conn, case_id)  # 404, CASE_ARCHIVED, CASE_INTEGRITY_HOLD
    ensure_consent_for_upload(conn, case_id)  # CONSENT_REF_MISSING
    ensure_real_data_allowed(load_active(conn), environment)  # REAL_DATA_DISABLED


def _view(r: Any) -> dict[str, Any]:
    return {"id": str(r[0]), "file_name": r[1], "sha256": str(r[2]).strip(), "mime": r[3],
            "size_bytes": r[4], "label": r[5], "attached_by": str(r[6]),
            "attached_at": r[7]}  # fmt: skip


def record_prescription(
    conn: psycopg.Connection[Any], who: Requester, store: BlobStore, case_id: str, *,
    body: IO[bytes], size: int, file_name: str, label: str | None, environment: str,
    now: datetime,
) -> dict[str, Any]:  # fmt: skip
    """Steps 3-4, inside the request transaction (the idempotency wrapper's)."""
    conn.execute('SELECT 1 FROM clinical."case" WHERE case_id = %s FOR UPDATE', (case_id,))
    check_gates(conn, case_id, environment)  # again: the case may have changed meanwhile
    if size == 0:
        raise ApiError("FILE_EMPTY")
    body.seek(0)
    mime = detect_type(body.read(SNIFF))
    body.seek(0)
    sha = put_blob(store, body, bucket="prescriptions")
    row = conn.execute(
        f"""
        INSERT INTO clinical.prescription (case_id, file_sha, file_name, mime, size_bytes, label,
                                           attached_by, attached_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}
        """,  # noqa: S608 - constant column list
        (case_id, sha, file_name, mime, size, label, who.user_id, now),
    ).fetchone()
    assert row is not None  # noqa: S101 - INSERT ... RETURNING
    conn.execute(
        """
        INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units, stats,
                                   lib_versions, display_only, bucket, size_bytes)
        VALUES (%s, %s, 'prescription_file', '{}', NULL, NULL, NULL, NULL, false,
                'prescriptions', %s)
        ON CONFLICT (case_id, sha256) DO NOTHING
        """,
        (case_id, sha, size),
    )
    aud.append(
        conn,
        aud.AuditEvent(
            "case.prescription_attached",
            who.user_id,
            who.role,
            object_type="prescription",
            object_id=str(row[0]),
            case_id=case_id,
            ui_session_id=who.ui_session_id,
            summary_after={"sha256": sha, "mime": mime, "size_bytes": size},
        ),
        now=now,
    )
    return _view(row)


def list_prescriptions(conn: psycopg.Connection[Any], case_id: str) -> list[dict[str, Any]]:
    """Every prescription of the case, newest first (metadata only)."""
    if conn.execute('SELECT 1 FROM clinical."case" WHERE case_id = %s',
                    (case_id,)).fetchone() is None:  # fmt: skip
        raise ApiError("NOT_FOUND")
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM clinical.prescription WHERE case_id = %s"  # noqa: S608 - constant column list
        " ORDER BY attached_at DESC, id",
        (case_id,),
    ).fetchall()
    return [_view(r) for r in rows]


def ensure_prescription_attached(conn: psycopg.Connection[Any], case_id: str) -> uuid.UUID:
    """Approval gate (FN-REV): the newest prescription of the case, or 409 PRESCRIPTION_MISSING."""
    row = conn.execute(
        "SELECT id FROM clinical.prescription WHERE case_id = %s"
        " ORDER BY attached_at DESC, id LIMIT 1",
        (case_id,),
    ).fetchone()
    if row is None:
        raise ApiError("PRESCRIPTION_MISSING")
    return uuid.UUID(str(row[0]))


# --- FN-CAS-07 ------------------------------------------------------------------------------------


def download_name(case_id: str, position: int, mime: str) -> str:
    """``J-xxxxxxxx_prescription_<n>.<ext>``: pseudonymous whatever the upload was called."""
    return f"{case_id}_prescription_{position}.{EXTENSIONS[mime]}"


def _prescription(conn: psycopg.Connection[Any], prescription_id: uuid.UUID) -> tuple[Any, ...]:
    row = conn.execute(
        """
        SELECT p.case_id, p.file_sha, p.mime,
               (SELECT count(*) FROM clinical.prescription o
                 WHERE o.case_id = p.case_id
                   AND (o.attached_at, o.id) <= (p.attached_at, p.id))
          FROM clinical.prescription p WHERE p.id = %s
        """,
        (prescription_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return (row[0], str(row[1]).strip(), row[2], int(row[3]))


router = APIRouter(prefix="/api/v1/prescriptions", responses=ERROR_RESPONSES)


@router.get(
    "/{prescription_id}/file",
    response_class=Response,
    responses={
        200: {"content": {m: {} for m in EXTENSIONS}, "description": "The stored file"},
        404: {"model": ErrorResponse, "description": "No such prescription"},
        500: {"model": ErrorResponse, "description": "BLOB_MISSING (integrity incident)"},
    },
)
def download_prescription(
    prescription_id: Annotated[uuid.UUID, Path()],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-07"))],
    may_access: CaseAccessCheck,
    conn: Db,
    store: Annotated[BlobStore, Depends(blob_store)],
    now: Clock,
    disposition: Annotated[
        Literal["attachment", "inline"],
        Query(description="inline: view in the browser; attachment: save"),
    ] = "attachment",
) -> Response:
    case_id, sha, mime, position = _prescription(conn, prescription_id)
    if not may_access(who, case_id):
        raise ApiError("ROLE_FORBIDDEN")
    try:
        content = store.get(sha)
    except (BlobNotFoundError, BlobIntegrityError):
        cases = sorted({c for c, _ in linked_cases(conn, sha)} | {case_id})
        hold_cases(conn, who, sha, cases, now())
        raise ApiError("BLOB_MISSING") from None
    except BlobStoreUnavailableError:
        raise ApiError("STORAGE_UNAVAILABLE") from None
    name = download_name(case_id, position, mime)
    response = logged_download(conn, who, ReadKind.PRESCRIPTION, case_id=case_id,
                               object_id=str(prescription_id), content=content,
                               media_type=mime, filename=name)  # fmt: skip
    response.headers["Content-Disposition"] = f'{disposition}; filename="{name}"'
    response.headers["ETag"] = f'"{sha}"'
    return response
