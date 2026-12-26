"""FN-SCN-01 Upload scan file (TSK-SCN-01-B; FR-010, FR-011, FR-015, SEC-07, SEC-12, SEC-17,
NFR-03).

Accepts a mesh file into a case and keeps the original byte for byte (FR-011); FN-SCN-02 parses
it in the worker. The format is decided from the content there (FN-KIO-01), never from the name.

1. **Gates, in this order** (``check_gates``), before a byte of the body is read and again
   inside the transaction: 409 CASE_ARCHIVED (or CASE_INTEGRITY_HOLD), 409 CONSENT_REF_MISSING
   (FN-CAS-04: the current reference must cover care), and the real-data gate (FN-CFG-08:
   409 REAL_DATA_DISABLED, or 409 CONFIG_NOT_SET while unset; a test environment holds
   synthetic data only and passes).
2. **Size cap S** (NFR-03): the deployment's ``JUDE_UPLOAD_MAX_BYTES``, in bytes so there is
   no MB / MiB doubt. It has no default in code (OD-03 sets it at pilot entry): unset or
   invalid -> 409 CONFIG_NOT_SET; so is the face cap N (``JUDE_MAX_FACES``) that the parse
   job enforces (FN-SCN-02). A larger body -> 413 FILE_TOO_LARGE, refused from the
   declared Content-Length when there is one and while streaming in any case, so an oversized
   body is never held in full. An empty body -> 422 FILE_EMPTY.
3. **Store and record** (``record_upload``, one transaction): the original into the blob store
   (FN-BLB-01, SHA-256 computed while streaming); a scan {status uploaded, original_sha,
   file_name, size, uploaded_by/at}; its ``scan_original`` artifact (DS-19); the parse job
   ``scan.parse.v1`` (FN-JOB-01, handled by FN-SCN-02); the ``scan.uploaded`` event. Answer
   202 {scan_id, job_id, original_sha, size_bytes}.

A refusal leaves the case unchanged (no scan, artifact, job or event). A blob written just
before a later failure stays as an unreferenced content-addressed object (FN-BLB-01).

The file name is kept on the scan for display only. It stays out of the audit event and the
logs: a clinic may name files after patients.
"""

from collections.abc import Mapping
from datetime import datetime
import os
from typing import IO, Any, Final

import psycopg

from jude_api.domain.cas.consent import ensure_consent_for_upload
from jude_api.domain.cfg.active import load_active
from jude_api.domain.cfg.privacy_gate import ensure_real_data_allowed
from jude_api.platform import aud
from jude_api.platform.authz import ensure_case_writable
from jude_api.platform.blb import BlobStore, put_blob
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester
from jude_api.platform.job import JobType, enqueue

CAP_ENV: Final = "JUDE_UPLOAD_MAX_BYTES"
FACE_CAP_ENV: Final = "JUDE_MAX_FACES"
PARSE: Final = JobType("scan.parse.v1", idempotent=True)
FILE_NAME_MAX: Final = 255


def upload_cap(env: Mapping[str, str] = os.environ) -> int:
    """NFR-03 upload cap S in bytes; 409 CONFIG_NOT_SET when the deployment has not set it."""
    raw = env.get(CAP_ENV, "")
    if not raw.isdigit() or int(raw) < 1:
        raise ApiError("CONFIG_NOT_SET")
    return int(raw)


def face_cap(env: Mapping[str, str] = os.environ) -> int:
    """NFR-03 face cap N for the parse job (FN-SCN-02); 409 CONFIG_NOT_SET when not set."""
    raw = env.get(FACE_CAP_ENV, "")
    if not raw.isdigit() or int(raw) < 1:
        raise ApiError("CONFIG_NOT_SET")
    return int(raw)


def check_gates(conn: psycopg.Connection[Any], case_id: str, environment: str) -> int | None:
    """FN-SCN-01 step 1, in order; returns the configuration version the gate read."""
    ensure_case_writable(conn, case_id)  # 404, CASE_ARCHIVED, CASE_INTEGRITY_HOLD
    ensure_consent_for_upload(conn, case_id)  # CONSENT_REF_MISSING
    return ensure_real_data_allowed(load_active(conn), environment).config_version


def record_upload(
    conn: psycopg.Connection[Any],
    who: Requester,
    store: BlobStore,
    case_id: str,
    *,
    body: IO[bytes],
    size: int,
    file_name: str,
    max_faces: int,
    environment: str,
    now: datetime,
) -> dict[str, Any]:
    """Step 3, inside the request transaction (the idempotency wrapper's)."""
    conn.execute('SELECT 1 FROM clinical."case" WHERE case_id = %s FOR UPDATE', (case_id,))
    check_gates(conn, case_id, environment)  # again: the case may have changed meanwhile
    if size == 0:
        raise ApiError("FILE_EMPTY")
    body.seek(0)
    sha = put_blob(store, body, bucket="scans")
    row = conn.execute(
        """
        INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                                   uploaded_by, uploaded_at)
        VALUES (%s, 'uploaded', %s, %s, %s, %s, %s) RETURNING id
        """,
        (case_id, sha, file_name, size, who.user_id, now),
    ).fetchone()
    assert row is not None  # noqa: S101 - INSERT ... RETURNING
    scan_id = row[0]
    conn.execute(
        """
        INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units, stats,
                                   lib_versions, display_only, bucket, size_bytes)
        VALUES (%s, %s, 'scan_original', '{}', NULL, NULL, NULL, NULL, false, 'scans', %s)
        ON CONFLICT (case_id, sha256) DO NOTHING
        """,
        (case_id, sha, size),
    )
    job = enqueue(conn, PARSE, requested_by=who.user_id, case_id=case_id, inputs=[sha],
                  params={"scan_id": str(scan_id), "max_faces": max_faces})  # fmt: skip
    aud.append(
        conn,
        aud.AuditEvent(
            "scan.uploaded",
            who.user_id,
            who.role,
            object_type="scan",
            object_id=str(scan_id),
            case_id=case_id,
            ui_session_id=who.ui_session_id,
            summary_after={"original_sha": sha, "size_bytes": size, "job_id": str(job.job_id)},
        ),
        now=now,
    )
    return {"scan_id": str(scan_id), "job_id": str(job.job_id), "original_sha": sha,
            "size_bytes": size}  # fmt: skip
