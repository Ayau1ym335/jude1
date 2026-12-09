"""FN-UIX-05 Region selection tools, server side (TSK-UIX-05-B; FR-020, FR-050, FR-179;
ALG-43 (a), ALG-33).

The viewer draws a display LOD; a selection made on it is only a hint. The server resolves it
on the **full-resolution** mesh, so the face ids an op stores never depend on the LOD:

    POST /api/v1/cases/{case_id}/artifacts/{sha}/selection
         {mode: "polygon", polygon: [[x, y], ...], view_projection: [16 numbers, row-major]}
       | {mode: "component", face_id}
      -> 202 {job_id, href}: the ``uix.select.v1`` job; ``GET /api/v1/jobs/{job_id}`` gives its
         report: face_ids (ascending), selected, mesh_faces

- **polygon** (lasso, brush): the stroke as a polygon in the viewer's normalised device
  coordinates (x, y in [-1, 1]; at least 3 points), with the camera's view-projection matrix:
  the faces whose centroids project inside or onto it (exact predicates; faces behind the
  camera never). Deterministic for given inputs.
- **component**: the whole connected component of the picked face.

The mesh must be a full-resolution mesh artifact of the case (scan_mm, scan_prepared, positive),
never a display LOD (INV-10); otherwise, or for a case outside the requester's scope, 404.
Selecting changes nothing: the job has no completion handler and writes no audit event; the
technician's op that uses the face ids is recorded by its own function (FN-SCN-11, FN-DES).
An empty selection is a valid answer, and the UI adds no op (FS).
"""

from typing import Annotated, Any, Final, Literal, Self

from fastapi import APIRouter, Depends, Path, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from jude_api.domain.uix.display import CASE_PATTERN, SHA_PATTERN, source_artifact
from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import CaseAccessCheck, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.job import JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

SELECT_JOB: Final = JobType("uix.select.v1", idempotent=True)  # deterministic, read-only
MAX_POLYGON_POINTS: Final = 4096  # the kernel's contract bound

Ndc = Annotated[float, Field(ge=-1.0, le=1.0, allow_inf_nan=False)]


class SelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["polygon", "component"]
    polygon: list[tuple[Ndc, Ndc]] | None = Field(
        default=None, min_length=3, max_length=MAX_POLYGON_POINTS,
        description="Selection polygon in normalised device coordinates (polygon mode)",
    )  # fmt: skip
    view_projection: list[Annotated[float, Field(allow_inf_nan=False)]] | None = Field(
        default=None, min_length=16, max_length=16,
        description="Camera view-projection matrix, 16 numbers row-major (polygon mode)",
    )  # fmt: skip
    face_id: int | None = Field(default=None, ge=0, description="Picked face (component mode)")

    @model_validator(mode="after")
    def _per_mode(self) -> Self:
        polygon_mode = self.mode == "polygon"
        if (self.polygon is not None) != polygon_mode or (
                self.view_projection is not None) != polygon_mode or (
                self.face_id is not None) == polygon_mode:  # fmt: skip
            raise ValueError("polygon + view_projection for polygon mode, face_id for component")
        return self


class SelectionQueued(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    href: str = Field(description="Poll this for the face ids (FN-JOB-03)")


router = APIRouter(prefix="/api/v1/cases", responses=ERROR_RESPONSES)


def queue_selection(conn: Any, who: Requester, case_id: str, sha: str,
                    body: SelectionRequest) -> dict[str, Any]:  # fmt: skip
    if source_artifact(conn, case_id, sha) is None:
        raise ApiError("NOT_FOUND")
    if body.mode == "polygon":
        assert body.polygon is not None and body.view_projection is not None  # noqa: S101
        vp = body.view_projection
        rows = [vp[i : i + 4] for i in range(0, 16, 4)]
        params: dict[str, Any] = {"mode": "polygon", "polygon": [list(p) for p in body.polygon],
                                  "view_projection": rows}  # fmt: skip
    else:
        params = {"mode": "component", "face_id": body.face_id}
    job = enqueue(conn, SELECT_JOB, inputs=[sha], params=params, requested_by=who.user_id,
                  case_id=case_id)  # fmt: skip
    return {"job_id": str(job.job_id), "href": f"/api/v1/jobs/{job.job_id}"}


@router.post(
    "/{case_id}/artifacts/{sha}/selection",
    response_model=SelectionQueued,
    status_code=202,
    responses={**IDEMPOTENT_RESPONSES,
               404: {"model": ErrorResponse, "description": "No such full-resolution mesh"}},
)  # fmt: skip
def post_selection(
    case_id: Annotated[str, Path(pattern=CASE_PATTERN)],
    sha: Annotated[str, Path(pattern=SHA_PATTERN)],
    body: SelectionRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-UIX-05"))],
    may_access: CaseAccessCheck,
    idem: IdempotentRequest,
    conn: Db,
) -> Response:
    if not may_access(who, case_id):
        raise ApiError("NOT_FOUND")  # an inaccessible case answers like an unknown one
    return idem.run(conn, lambda: queue_selection(conn, who, case_id, sha, body),
                    response_model=SelectionQueued, status_code=202)  # fmt: skip
