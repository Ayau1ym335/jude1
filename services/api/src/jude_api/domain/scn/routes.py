"""FN-SCN-01 route (TSK-SCN-01-B): a technician uploads a scan file into a case.

    POST /api/v1/cases/{case_id}/scans?file_name=<name>
         Content-Type: application/octet-stream, body = the file's bytes
         -> 202 {scan_id, job_id, original_sha, size_bytes}

The body is the file itself, streamed: a multipart parser would be one more component reading
untrusted input (SEC-07) for no gain, and the walking skeleton already uploads this way. The
file name travels in the query (URL-encoded, so any script works) and is kept for display only.

Refusals, in this order: 409 CASE_ARCHIVED / CASE_INTEGRITY_HOLD, 409 CONSENT_REF_MISSING,
409 REAL_DATA_DISABLED or CONFIG_NOT_SET (the real-data gate), 409 CONFIG_NOT_SET (no upload
cap), 413 FILE_TOO_LARGE, 422 FILE_EMPTY; also 404, 403 for a clinic admin, 422 REQUEST_INVALID.
"""

import hashlib
import tempfile
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.scn import upload
from jude_api.platform.authz import ActionCheck
from jude_api.platform.blb import BlobStore, blob_store
from jude_api.platform.config_safety import environment
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentUpload
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse
from jude_platform.blobs import SPOOL_MAX

router = APIRouter(prefix="/api/v1/cases", responses=ERROR_RESPONSES)


class Uploaded(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    job_id: str = Field(description="The parse job (FN-SCN-02)")
    original_sha: str = Field(description="SHA-256 of the stored original, byte for byte")
    size_bytes: int


@router.post(
    "/{case_id}/scans",
    response_model=Uploaded,
    status_code=202,
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such case"},
        409: {"model": ErrorResponse, "description": "CASE_ARCHIVED, CONSENT_REF_MISSING, "
              "REAL_DATA_DISABLED, CONFIG_NOT_SET"},
        413: {"model": ErrorResponse, "description": "FILE_TOO_LARGE"},
    },
)  # fmt: skip
async def upload_scan(
    request: Request,
    case_id: Annotated[str, Path(pattern=r"^J-[0-9A-HJKMNP-TV-Z]{8}$")],
    file_name: Annotated[
        str,
        Query(
            min_length=1,
            max_length=upload.FILE_NAME_MAX,
            pattern=r"^[^/\\\x00-\x1f\x7f]+$",  # no path separators, no control characters
            description="Name of the uploaded file (display only), URL-encoded",
        ),
    ],
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-01"))],
    key: IdempotentUpload,
    conn: Db,
    store: Annotated[BlobStore, Depends(blob_store)],
    env: Annotated[str, Depends(environment)],
    now: Clock,
) -> Response:  # fmt: skip
    def gates() -> None:
        with conn.transaction():  # step 1 before any byte of the body is read
            upload.check_gates(conn, case_id, env)

    await run_in_threadpool(gates)
    cap = upload.upload_cap()
    max_faces = upload.face_cap()
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > cap:
        raise ApiError("FILE_TOO_LARGE")
    with tempfile.SpooledTemporaryFile(max_size=SPOOL_MAX) as body:
        digest, size = hashlib.sha256(), 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > cap:
                raise ApiError("FILE_TOO_LARGE")
            digest.update(chunk)
            body.write(chunk)
        idem = key.bind(digest.hexdigest())

        def record() -> dict[str, Any]:
            return upload.record_upload(
                conn, who, store, case_id, body=body, size=size, file_name=file_name,
                max_faces=max_faces, environment=env, now=now(),
            )  # fmt: skip

        return await run_in_threadpool(idem.run, conn, record, response_model=Uploaded,
                                       status_code=202)  # fmt: skip
