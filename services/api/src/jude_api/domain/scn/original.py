"""FN-SCN-12 Download original scan (TSK-SCN-12-B; FR-011, SEC-15, SEC-16).

    GET /api/v1/scans/{scan_id}/original  -> the uploaded bytes, byte for byte (FR-011)

1. **Authorise**: the FN-SCN-12 action (technician) and the case scope (FN-IAM-04).
2. **Read** the original through the blob store, which re-hashes what it reads (FN-BLB-01): a
   missing or corrupted original is an integrity incident, handled as for every blob read
   (FN-BLB-02: 500 BLOB_MISSING, and the cases linking it are put on hold).
3. **Log** the read (FN-AUD-02, ``blob.read``), committed before a byte is sent.
4. **Name**: ``J-xxxxxxxx_scan_<n>.<ext>``, never the uploaded name, which may identify the
   patient (SEC-16). ``n`` is the scan's position in its case (upload order, 1-based); ``ext``
   comes from the format detected from the content (FN-SCN-02), or from the uploaded name's
   extension while the scan is not parsed yet, and is ``bin`` when neither is known.

Unknown scan -> 404 NOT_FOUND. The SHA-256 of the original is in the response's ETag and in
the case contents (FN-CAS-02), so the download can be checked against it.
"""

from typing import Annotated, Any, Final
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg

from jude_api.platform.aud_read import ReadKind, logged_download
from jude_api.platform.authz import ActionCheck
from jude_api.platform.blb import (
    BlobIntegrityError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreUnavailableError,
    blob_store,
)
from jude_api.platform.blb_routes import hold_cases, linked_cases
from jude_api.platform.deps import CaseAccessCheck, Clock, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

EXTENSIONS: Final = {"stl_binary": "stl", "stl_ascii": "stl", "obj": "obj",
                     "ply_ascii": "ply", "ply_bin_le": "ply", "ply_bin_be": "ply"}  # fmt: skip
KNOWN: Final = frozenset(EXTENSIONS.values())

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)


def download_name(case_id: str, position: int, file_format: str | None, file_name: str) -> str:
    """``J-xxxxxxxx_scan_<n>.<ext>``: pseudonymous whatever the upload was called."""
    ext = EXTENSIONS.get(file_format or "")
    if ext is None:
        given = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
        ext = given if given in KNOWN else "bin"
    return f"{case_id}_scan_{position}.{ext}"


def _scan(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> tuple[Any, ...]:
    row = conn.execute(
        """
        SELECT s.case_id, s.original_sha, s.file_format, s.file_name,
               (SELECT count(*) FROM geometry.scan o
                 WHERE o.case_id = s.case_id
                   AND (o.uploaded_at, o.id) <= (s.uploaded_at, s.id))
          FROM geometry.scan s WHERE s.id = %s
        """,
        (scan_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return tuple(row)


@router.get(
    "/{scan_id}/original",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The original bytes"},
        404: {"model": ErrorResponse, "description": "No such scan"},
        500: {"model": ErrorResponse, "description": "BLOB_MISSING (integrity incident)"},
    },
)
def download_original(
    scan_id: Annotated[uuid.UUID, Path()],
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-12"))],
    may_access: CaseAccessCheck,
    conn: Db,
    store: Annotated[BlobStore, Depends(blob_store)],
    now: Clock,
) -> Response:
    case_id, sha, file_format, file_name, position = _scan(conn, scan_id)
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
    response = logged_download(
        conn, who, ReadKind.SCAN_BLOB, case_id=case_id, object_id=sha, content=content,
        media_type="application/octet-stream",
        filename=download_name(case_id, int(position), file_format, file_name),
    )  # fmt: skip
    response.headers["ETag"] = f'"{sha}"'
    return response
