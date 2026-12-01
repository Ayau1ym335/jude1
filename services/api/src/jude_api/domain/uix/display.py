"""FN-UIX-02 3D viewer, server side (TSK-UIX-02-B; ALG-56, TD-01, TD-11, TD-17; NFR-02, NFR-03,
FR-047, SAF-03).

The viewer shows a **display LOD** of a case mesh: a display_only copy (INV-10) decimated to the
deployment's face budget and encoded as jude-mesh/1 (FN-KOP-04). The viewer never produces a
stored coordinate: picks on the LOD are hints that the server resolves on the full-resolution
mesh (FN-KAN-01), and every value it shows comes from a server response.

**Who makes a LOD.** The function that produces a mesh also produces its LOD, in its own job
and under its own audit event (FS: frame confirmation, regeneration, review evidence ...). This
module gives those owners the shared pieces:

1. ``display_budget``: the face budget (PM-10). It is a deployment setting,
   ``JUDE_DISPLAY_LOD_FACES``, with **no default in code** (it is TBD until BM-04 and the
   clinic's client inventory, EXT-02/EXT-03). Unset or invalid -> 409 CONFIG_NOT_SET.
2. ``enqueue_display_lod``: queue the worker job ``display.lod.v1`` for a source artifact of
   the case, in the caller's transaction (FN-JOB-01). The source must be a stored mesh of that
   case that is not itself display_only (INV-10).
3. ``record_display_lod``: in the owner's completion handler, register the job's output as a
   ``display_lod`` artifact of the case (DS-19): its parent is the source artifact, it is
   display_only, and its stats carry the face counts and the budget. Registering the same LOD
   twice is a no-op (artifacts are immutable and content-addressed).

**Read endpoint.** ``GET /api/v1/cases/{case_id}/artifacts/{sha}/display-lod`` answers with the
LOD of a case artifact at the current budget: its SHA (fetched through ``/api/v1/blobs``,
FN-BLB-02, which logs the read), its face and vertex counts and its frame. No LOD yet (or none
at the current budget) -> 404 NOT_FOUND; the owner's job makes one.
"""

from collections.abc import Mapping
import os
from typing import Annotated, Any, Final
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from psycopg.types.json import Jsonb

from jude_api.platform.authz import ActionCheck
from jude_api.platform.deps import CaseAccessCheck, Db, Requester
from jude_api.platform.errors import ApiError
from jude_api.platform.job import EnqueuedJob, JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, DisplayLodResponse, ErrorResponse

BUDGET_ENV: Final = "JUDE_DISPLAY_LOD_FACES"
DISPLAY_LOD_JOB: Final = JobType("display.lod.v1", idempotent=True)  # deterministic (X-01)
OUTPUT: Final = "display_lod"
FORMAT: Final = "jude-mesh/1"
MESH_KINDS: Final = frozenset({"scan_mm", "scan_prepared", "positive"})  # jude-arr/1 meshes
SHA_PATTERN: Final = "^[0-9a-f]{64}$"
CASE_PATTERN: Final = "^J-[0-9A-HJKMNP-TV-Z]{8}$"  # clinical.case CHECK


def display_budget(env: Mapping[str, str] = os.environ) -> int:
    """PM-10 display face budget from the deployment; 409 CONFIG_NOT_SET when not set."""
    raw = env.get(BUDGET_ENV, "")
    if not raw.isdigit() or int(raw) < 1:
        raise ApiError("CONFIG_NOT_SET")
    return int(raw)


def budget_dependency() -> int:
    """The budget as a request dependency (overridden in tests)."""
    return display_budget()


Budget = Annotated[int, Depends(budget_dependency)]


def source_artifact(
    conn: psycopg.Connection[Any], case_id: str, sha: str
) -> tuple[str, str | None] | None:
    """(kind, frame) of a mesh artifact of the case that may be shown, else None."""
    row = conn.execute(
        "SELECT kind, frame FROM data.artifact"
        " WHERE case_id = %s AND sha256 = %s AND NOT display_only AND kind = ANY(%s)",
        (case_id, sha, sorted(MESH_KINDS)),
    ).fetchone()
    return None if row is None else (row[0], row[1])


def enqueue_display_lod(
    conn: psycopg.Connection[Any],
    *,
    case_id: str,
    source_sha: str,
    target_faces: int,
    requested_by: uuid.UUID,
) -> EnqueuedJob:
    """Queue ``display.lod.v1`` for a mesh artifact of the case, in the caller's transaction."""
    if source_artifact(conn, case_id, source_sha) is None:
        raise ApiError("NOT_FOUND")
    return enqueue(
        conn,
        DISPLAY_LOD_JOB,
        inputs=[source_sha],
        params={"target_faces": target_faces},
        requested_by=requested_by,
        idempotency_key=f"display_lod:{source_sha}:{target_faces}",
        case_id=case_id,
    )


def record_display_lod(
    conn: psycopg.Connection[Any], case_id: str, result: Mapping[str, Any]
) -> str:
    """Register a succeeded ``display.lod.v1`` result as a display_lod artifact; its SHA.

    Called by the owner's completion handler, in its transaction (FN-JOB-04). The result is the
    job-result/1 envelope with ``output_blobs`` (worker blob I/O).
    """
    out = result["output_blobs"][OUTPUT]
    if out["format"] != FORMAT or result.get("status") != "ok":
        raise ValueError("not a display.lod.v1 output")
    report = result["report"]
    source = report["source_sha256"]
    if source_artifact(conn, case_id, source) is None:
        raise ValueError("the LOD's source is not a mesh artifact of this case")
    stats = {k: report[k] for k in ("faces", "vertices", "source_faces", "decimated",
                                    "target_faces")}  # fmt: skip
    conn.execute(
        """
        INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units, stats,
                                   lib_versions, display_only, bucket, size_bytes)
        VALUES (%s, %s, 'display_lod', %s, %s, 'mm', %s, %s, true, 'artifacts', %s)
        ON CONFLICT (case_id, sha256) DO NOTHING
        """,
        (case_id, out["sha256"], [source], report["frame"], Jsonb(stats),
         Jsonb(result.get("lib_versions", {})), out["size_bytes"]),
    )  # fmt: skip
    return str(out["sha256"])


def find_display_lod(
    conn: psycopg.Connection[Any], case_id: str, source_sha: str, target_faces: int
) -> dict[str, Any] | None:
    """The display_lod artifact of ``source_sha`` at this budget (the oldest one), or None."""
    row = conn.execute(
        """
        SELECT sha256, stats, frame, size_bytes FROM data.artifact
         WHERE case_id = %s AND kind = 'display_lod' AND display_only
           AND parent_shas = ARRAY[%s]::char(64)[]
           AND (stats ->> 'target_faces')::bigint = %s
         ORDER BY created_at, sha256 LIMIT 1
        """,
        (case_id, source_sha, target_faces),
    ).fetchone()
    if row is None:
        return None
    sha, stats, frame, size = row
    return {
        "sha256": sha,
        "source_sha256": source_sha,
        "format": FORMAT,
        "faces": stats["faces"],
        "vertices": stats["vertices"],
        "source_faces": stats["source_faces"],
        "decimated": stats["decimated"],
        "target_faces": stats["target_faces"],
        "frame": frame,
        "size_bytes": size,
        "href": f"/api/v1/blobs/{sha}",
    }


router = APIRouter(prefix="/api/v1/cases", responses=ERROR_RESPONSES)


@router.get(
    "/{case_id}/artifacts/{sha}/display-lod",
    response_model=DisplayLodResponse,
    responses={
        404: {"model": ErrorResponse, "description": "No such mesh in the case, or no LOD yet"},
        409: {"model": ErrorResponse, "description": "CONFIG_NOT_SET: no display budget"},
    },
)
def get_display_lod(
    case_id: Annotated[str, Path(pattern=CASE_PATTERN)],
    sha: Annotated[str, Path(pattern=SHA_PATTERN)],
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
    budget: Budget,
    response: Response,
) -> dict[str, Any]:
    if not may_access(who, case_id):
        raise ApiError("NOT_FOUND")  # an inaccessible case answers like an unknown one
    if source_artifact(conn, case_id, sha) is None:
        raise ApiError("NOT_FOUND")
    lod = find_display_lod(conn, case_id, sha, budget)
    conn.commit()
    if lod is None:
        raise ApiError("NOT_FOUND")
    response.headers["Cache-Control"] = "no-store"
    return lod
