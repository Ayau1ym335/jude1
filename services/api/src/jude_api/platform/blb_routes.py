"""FN-BLB-02 Retrieve blob with case scope (TSK-BLB-02-A; FR-002, SEC-15, SEC-16, TD-13).

``GET /api/v1/blobs/{sha}`` serves a stored object only to a user who may see a case it
belongs to. A SHA is not a capability: knowing it grants nothing.

1. **Resolve** the blob → artifact → case links (FR-002, DS-19). One blob can belong to more
   than one case. Prescription files are not served here: they live in their own bucket and
   are read through FN-CAS-07.
2. **Authorise**: the action is FN-CAS-02 (read case contents, FN-IAM-04); the case scope is
   ``case_access``. Of the linked cases the user may see, the smallest case id is used, so
   the answer is deterministic. No accessible link → 403 ROLE_FORBIDDEN. An unknown SHA gets
   the same answer, so blob existence cannot be probed.
3. **Log the read** (FN-AUD-02): the event is committed before a byte is sent; no audit means
   no data (503 AUDIT_UNAVAILABLE).
4. **Serve** the bytes with ``ETag: "<sha>"``. The store re-hashes every read (FN-BLB-01).

**Missing blob.** An object that is linked but missing from storage, or that fails its hash
check, is an integrity incident:
- every linked case gets an integrity hold (read-only, migration 0008);
- each case gets a ``blob.integrity_failed`` audit event, committed in its own transaction;
- the answer is 500 BLOB_MISSING.

A storage outage is not an incident: it answers 503 STORAGE_UNAVAILABLE.
"""

import logging
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from psycopg import pq

from jude_api.platform import aud
from jude_api.platform.aud_read import ReadKind, record_read
from jude_api.platform.authz import ActionCheck
from jude_api.platform.blb import (
    BlobIntegrityError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreUnavailableError,
    blob_store,
)
from jude_api.platform.deps import CaseAccessCheck, Clock, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

log = logging.getLogger("jude_api.blb_routes")
BLOBS_PREFIX: Final = "/api/v1/blobs"
NOT_SERVED: Final = frozenset({"prescription_file"})  # own bucket and endpoint (FN-CAS-07)

# DS-19 artifact kind -> FN-AUD-02 read event
READ_KIND: Final = {
    "scan_original": ReadKind.SCAN_BLOB,
    "scan_mm": ReadKind.SCAN_BLOB,
    "scan_prepared": ReadKind.SCAN_BLOB,
    "positive": ReadKind.GEOMETRY_BLOB,
    "deviation_field": ReadKind.GEOMETRY_BLOB,
    "integrity_report": ReadKind.GEOMETRY_BLOB,
    "display_lod": ReadKind.DISPLAY_MESH,
    "export_stl": ReadKind.EXPORT,
    "manifest": ReadKind.EXPORT,
    "report_pdf": ReadKind.REPORT,
}


def linked_cases(conn: psycopg.Connection[Any], sha: str) -> list[tuple[str, str]]:
    """(case_id, kind) of every artifact with this SHA, ordered by case id."""
    rows = conn.execute(
        "SELECT case_id, kind FROM data.artifact WHERE sha256 = %s ORDER BY case_id", (sha,)
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def hold_cases(conn: psycopg.Connection[Any], who: Requester, sha: str, cases: list[str],
               now: Any) -> None:  # fmt: skip
    """Integrity incident: hold every linked case and record it, in one committed transaction."""
    try:
        if conn.info.transaction_status == pq.TransactionStatus.INTRANS:
            conn.commit()  # the request only read so far
        with conn.transaction():
            conn.execute(
                'UPDATE clinical."case" SET integrity_hold_at = %s, integrity_hold_sha = %s'
                " WHERE case_id = ANY(%s) AND integrity_hold_at IS NULL",
                (now, sha, cases),
            )
            for case_id in cases:
                aud.append(conn, aud.AuditEvent(
                    "blob.integrity_failed", who.user_id, who.role, object_type="blob",
                    object_id=sha, case_id=case_id, ui_session_id=who.ui_session_id,
                ))  # fmt: skip
    except Exception:  # the refusal stands; the incident is in the log for the operator
        log.exception("blob.integrity_incident_not_recorded")


router = APIRouter(prefix=BLOBS_PREFIX, responses=ERROR_RESPONSES)


@router.get(
    "/{sha}",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The stored bytes"},
        403: {"model": ErrorResponse, "description": "No accessible case links this blob"},
        500: {"model": ErrorResponse, "description": "BLOB_MISSING (integrity incident)"},
    },
)
def get_blob(
    sha: Annotated[str, Path(pattern="^[0-9a-f]{64}$")],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
    store: Annotated[BlobStore, Depends(blob_store)],
    now: Clock,
) -> Response:
    links = [(c, k) for c, k in linked_cases(conn, sha) if k not in NOT_SERVED]
    visible = [(c, k) for c, k in links if may_access(who, c)]
    if not visible:
        raise ApiError("ROLE_FORBIDDEN")
    case_id, kind = visible[0]
    try:
        content = store.get(sha)
    except (BlobNotFoundError, BlobIntegrityError):
        log.error("blob.missing", extra={"error_code": "BLOB_MISSING"})
        hold_cases(conn, who, sha, sorted({c for c, _ in links}), now())
        raise ApiError("BLOB_MISSING") from None
    except BlobStoreUnavailableError:
        log.warning("blob.store_unavailable")
        raise ApiError("STORAGE_UNAVAILABLE") from None
    record_read(conn, who, READ_KIND[kind], case_id=case_id, object_id=sha)
    return Response(
        content,
        media_type="application/octet-stream",
        headers={"ETag": f'"{sha}"', "Cache-Control": "private, no-store"},
    )
