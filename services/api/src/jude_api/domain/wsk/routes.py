"""XC-WSK-01 walking-skeleton routes (IDR-31): mounted only when JUDE_ENVIRONMENT=test.

    POST /api/v1/dev/wsk/runs                          upload a phantom STL      -> 202 job
    GET  /api/v1/dev/wsk/runs/{case_id}                where the run is
    POST /api/v1/dev/wsk/versions/{version_id}/approve minimal test_only approval -> 201
    POST /api/v1/dev/wsk/approvals/{approval_id}/export export + re-import check  -> 202 job

Job status is FN-JOB-03 (/api/v1/jobs/{id}); the positive's display LOD is FN-UIX-02; every
file is downloaded through FN-BLB-02 (/api/v1/blobs/{sha}). The routes use the authorisation,
session, idempotency and audit of the product routes, with the action of the function each
step stands for.
"""

from typing import Annotated, Any
import uuid

from fastapi import APIRouter, Body, Depends, Path, Response
from pydantic import BaseModel, ConfigDict

from jude_api.domain.wsk import pipeline
from jude_api.platform.authz import ActionCheck
from jude_api.platform.blb import BlobStore, blob_store
from jude_api.platform.deps import Clock, Db, Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.schemas import ERROR_RESPONSES

PREFIX = "/api/v1/dev/wsk"
router = APIRouter(prefix=PREFIX, responses=ERROR_RESPONSES, tags=["test-only"])


class RunStarted(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    scan_id: str
    job_id: str


class Approved(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approval_id: str
    design_version_id: str
    geometry_sha: str


class Queued(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str


@router.post("/runs", response_model=RunStarted, status_code=202, responses=IDEMPOTENT_RESPONSES)
def start_run(
    body: Annotated[bytes, Body(media_type="application/octet-stream")],
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-01"))],
    idem: IdempotentRequest,
    conn: Db,
    store: Annotated[BlobStore, Depends(blob_store)],
) -> Response:
    return idem.run(
        conn,
        lambda: pipeline.start_run(conn, who, store, body),
        response_model=RunStarted,
        status_code=202,
    )


@router.get("/runs/{case_id}")
def get_run(
    case_id: Annotated[str, Path(pattern="^J-[0-9A-HJKMNP-TV-Z]{8}$")],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    conn: Db,
    response: Response,
) -> dict[str, Any]:
    summary = pipeline.run_summary(conn, case_id)
    conn.commit()
    response.headers["Cache-Control"] = "no-store"
    return summary


@router.post(
    "/versions/{version_id}/approve",
    response_model=Approved,
    status_code=201,
    responses=IDEMPOTENT_RESPONSES,
)
def approve(
    version_id: uuid.UUID,
    who: Annotated[Requester, Depends(ActionCheck("FN-REV-04"))],
    idem: IdempotentRequest,
    conn: Db,
) -> Response:
    return idem.run(
        conn,
        lambda: pipeline.approve(conn, who, version_id),
        response_model=Approved,
        status_code=201,
    )


@router.post(
    "/approvals/{approval_id}/export",
    response_model=Queued,
    status_code=202,
    responses=IDEMPOTENT_RESPONSES,
)
def export(
    approval_id: uuid.UUID,
    who: Annotated[Requester, Depends(ActionCheck("FN-EXP-01"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    def queue() -> dict[str, str]:
        job = pipeline.request_export(conn, who, approval_id, now())
        return {"job_id": str(job.job_id)}

    return idem.run(conn, queue, response_model=Queued, status_code=202)


def completion_handlers() -> dict[str, Any]:
    """FN-JOB-04 handlers of the test-only job types."""
    return {
        pipeline.PREPARE.name: pipeline.PrepareCompletion(),
        pipeline.EXPORT.name: pipeline.ExportCompletion(),
    }


__all__ = ["completion_handlers", "router"]
