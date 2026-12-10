"""FN-SCN-04 Confirm length unit and convert to millimetres (TSK-SCN-04-B; FR-012, SAF-04; ALG-30).

STL, OBJ and PLY carry no unit. The technician states it; nothing is guessed (R-03, IDR-24).

    GET  /api/v1/scans/{scan_id}/unit           the four candidates, and the state
    POST /api/v1/scans/{scan_id}/confirm-unit   {unit: mm | cm | m | inch}

1. **Show** (GET): the bounding-box extents of the parsed mesh under each of the four units,
   side by side, sorted largest first; no unit is preselected or proposed (OQ-FS-15,
   IDR-24). Plus the scan's state: case confirmed, unit stated / pending / confirmed, and the
   ``scan_mm`` SHA once it exists.
2. **Confirm** (POST, technician): the case must be writable and the case association confirmed
   (409 CASE_ASSOC_NOT_CONFIRMED, FN-SCN-03), the scan ``parsed`` (else 409 ILLEGAL_STATE). The
   statement (unit, who, when) is recorded on the scan and the ``scan.to_mm.v1`` job queued:
   the worker runs ``units.to_mm`` v1 (FN-KFR-01), V_mm = s · V_file exactly in float64 with
   s = 1, 10, 1000, 25.4. Stating the same unit again answers with the current state and queues
   nothing; a different unit once one is stated is 409 ILLEGAL_STATE (no silent re-scaling).
3. **Complete** (the job's completion handler, FN-JOB-04): the ``scan_mm`` artifact is
   registered (F_scan, mm, parent: the parsed mesh), the scan becomes ``unit_confirmed`` and
   ``scan.unit_confirmed`` is emitted with the unit, the factor and the op. If the job fails,
   the statement is withdrawn (the technician can state the unit again) and the same event
   records the failure, so every statement ends in exactly one event.
4. **Gate** (``ensure_unit_confirmed``): landmark, frame, measurement and design steps call it
   before any geometry use. It refuses with CASE_ASSOC_NOT_CONFIRMED first, then with 409
   UNIT_NOT_CONFIRMED until ``scan_mm`` exists.

The factors are the definitions of the units (ALG-30), not configurable values; they equal the
kernel's ``UNIT_FACTORS`` (a test holds them together). The integrity report (FN-SCN-05) and the
plausible-size check (FN-SCN-08) follow the confirmation with their own tasks.
"""

from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal
import uuid

from fastapi import APIRouter, Depends, Path, Response
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from jude_api.domain.scn.confirm import ensure_case_confirmed
from jude_api.domain.scn.integrity import enqueue_integrity
from jude_api.domain.scn.size_check import enqueue_size_check
from jude_api.platform import aud
from jude_api.platform.authz import ActionCheck, ensure_case_writable
from jude_api.platform.completion import FinishedJob
from jude_api.platform.deps import CaseAccessCheck, Clock, Db
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import IDEMPOTENT_RESPONSES, IdempotentRequest
from jude_api.platform.job import JobType, enqueue
from jude_api.platform.schemas import ERROR_RESPONSES, ErrorResponse

UNIT_FACTORS: Final[Mapping[str, float]] = MappingProxyType(
    {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4}
)
Unit = Literal["mm", "cm", "m", "inch"]
TO_MM: Final = JobType("scan.to_mm.v1", idempotent=True)
OUTPUT: Final = "scan_mm"

_SCAN = """
    SELECT s.id, s.case_id, s.status, s.import_sha, s.import_report, s.case_confirmed_at,
           s.unit, s.unit_confirmed_by, s.unit_confirmed_at, s.unit_job_id, s.mm_sha
      FROM geometry.scan s WHERE s.id = %s
"""


def candidates(report: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Extents of the parsed mesh under each unit, largest first; [] without a bounding box."""
    lo, hi = (report or {}).get("bbox_min"), (report or {}).get("bbox_max")
    if lo is None or hi is None:
        return []
    extents = [float(b) - float(a) for a, b in zip(lo, hi, strict=True)]
    return [{"unit": unit, "factor": s, "extents_mm": sorted((e * s for e in extents),
                                                             reverse=True)}
            for unit, s in UNIT_FACTORS.items()]  # fmt: skip


def _row(conn: psycopg.Connection[Any], scan_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = conn.execute(_SCAN + (" FOR UPDATE" if lock else ""), (scan_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    return row


def _sha(value: Any) -> str | None:
    return str(value).strip() if value else None


def _view(row: Any) -> dict[str, Any]:
    unit, mm_sha = row[6], _sha(row[10])
    return {
        "scan_id": str(row[0]),
        "case_id": row[1],
        "status": row[2],
        "import_sha": _sha(row[3]),
        "case_confirmed": row[5] is not None,
        "candidates": candidates(row[4]) if row[3] else [],
        "unit": unit,
        "unit_pending": unit is not None and mm_sha is None,
        "unit_confirmed": mm_sha is not None,
        "unit_confirmed_by": str(row[7]) if row[7] else None,
        "unit_confirmed_at": row[8],
        "job_id": str(row[9]) if row[9] else None,
        "mm_sha": mm_sha,
    }


def unit_view(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> dict[str, Any]:
    return _view(_row(conn, scan_id))


def confirm_unit(
    conn: psycopg.Connection[Any], who: Requester, scan_id: uuid.UUID, unit: str, *,
    now: datetime,
) -> dict[str, Any]:  # fmt: skip
    if unit not in UNIT_FACTORS:  # the request model allows only the four; keep the domain whole
        raise ApiError("REQUEST_INVALID")
    row = _row(conn, scan_id, lock=True)
    if row[6] is not None:
        if row[6] == unit:
            return _view(row)  # the same statement again: nothing new to do
        state = "confirmed" if row[10] else "pending"
        raise ApiError("ILLEGAL_STATE", gates=[Gate("ILLEGAL_STATE",
                                                    detail=f"unit {row[6]} {state}")])  # fmt: skip
    ensure_case_writable(conn, row[1])
    ensure_case_confirmed(conn, scan_id)
    if row[2] != "parsed":
        raise ApiError("ILLEGAL_STATE", gates=[Gate("ILLEGAL_STATE", detail=f"scan {row[2]}")])
    parsed = _sha(row[3])
    assert parsed is not None  # noqa: S101 - a parsed scan has its import_sha (0014 CHECK)
    job = enqueue(conn, TO_MM, requested_by=who.user_id, case_id=row[1], inputs=[parsed],
                  params={"scan_id": str(scan_id), "unit": unit})  # fmt: skip
    conn.execute(
        """UPDATE geometry.scan SET unit = %s, unit_confirmed_by = %s, unit_confirmed_at = %s,
                  unit_job_id = %s WHERE id = %s""",
        (unit, who.user_id, now, job.job_id, scan_id),
    )
    return _view(_row(conn, scan_id))


def ensure_unit_confirmed(conn: psycopg.Connection[Any], scan_id: uuid.UUID) -> None:
    """Downstream gate: 404, then CASE_ASSOC_NOT_CONFIRMED, then UNIT_NOT_CONFIRMED until the
    scan exists in mm."""
    ensure_case_confirmed(conn, scan_id)
    row = conn.execute("SELECT unit, mm_sha FROM geometry.scan WHERE id = %s",
                       (scan_id,)).fetchone()  # fmt: skip
    assert row is not None  # noqa: S101 - ensure_case_confirmed found it
    if row[1] is None:
        detail = f"unit {row[0]} pending" if row[0] else "unit not stated"
        raise ApiError("UNIT_NOT_CONFIRMED", gates=[Gate("UNIT_NOT_CONFIRMED", detail=detail)])


# --- job completion (FN-JOB-04) ------------------------------------------------------------------


class ToMmCompletion:
    """FN-JOB-04 handler of scan.to_mm.v1."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        row = conn.execute(
            """SELECT 1 FROM geometry.scan
                WHERE id = %s AND unit_job_id = %s AND status = 'parsed' AND mm_sha IS NULL
                  FOR UPDATE""",
            (job.payload["params"]["scan_id"], job.id),
        ).fetchone()
        return row is not None

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        params = job.payload["params"]
        scan_id, unit = params["scan_id"], params["unit"]
        (parsed,) = job.payload["inputs"]
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - confirm_unit sets it

        def event(summary: dict[str, Any]) -> aud.AuditEvent:
            return aud.AuditEvent("scan.unit_confirmed", job.requested_by, None,
                                  object_type="scan", object_id=str(scan_id), case_id=case_id,
                                  summary_before={"unit": None},
                                  summary_after={"unit": unit, **summary})  # fmt: skip

        if job.status == "failed" or job.result is None:
            reason = job.error_code or "JOB_HANDLER_ERROR"
            conn.execute(
                """UPDATE geometry.scan SET unit = NULL, unit_confirmed_by = NULL,
                          unit_confirmed_at = NULL, unit_job_id = NULL WHERE id = %s""",
                (scan_id,),
            )
            return event({"outcome": "failed", "reason": reason})

        report = dict(job.result["report"])
        blob = job.result["output_blobs"][OUTPUT]
        conn.execute(
            """
            INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units, stats,
                                       lib_versions, display_only, bucket, size_bytes)
            VALUES (%s, %s, 'scan_mm', %s, 'F_scan', 'mm', %s, %s, false, 'artifacts', %s)
            ON CONFLICT (case_id, sha256) DO NOTHING
            """,
            (case_id, blob["sha256"], [parsed], Jsonb(report),
             Jsonb(job.result.get("lib_versions", {})), blob["size_bytes"]),
        )  # fmt: skip
        conn.execute(
            "UPDATE geometry.scan SET status = 'unit_confirmed', mm_sha = %s WHERE id = %s",
            (blob["sha256"], scan_id),
        )
        enqueue_integrity(
            conn,
            scan_id=scan_id,
            case_id=case_id,
            mm_sha=blob["sha256"],
            requested_by=job.requested_by,
        )  # FN-SCN-04 step 3: FN-SCN-05
        enqueue_size_check(  # FN-SCN-04 step 3: FN-SCN-08
            conn,
            scan_id=scan_id,
            case_id=case_id,
            mm_sha=blob["sha256"],
            requested_by=job.requested_by,
        )
        return event({"outcome": "confirmed", "factor": report.get("factor"),
                      "op_type": report.get("op_type"), "op_version": report.get("op_version"),
                      "mm_sha": blob["sha256"]})  # fmt: skip


def completion_handlers() -> dict[str, Any]:
    return {TO_MM.name: ToMmCompletion()}


# --- routes --------------------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1/scans", responses=ERROR_RESPONSES)
ScanId = Annotated[uuid.UUID, Path()]


class UnitCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: Unit
    factor: float
    extents_mm: list[float] = Field(description="Bounding-box extents in mm, largest first")


class ScanUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_id: str
    case_id: str
    status: str
    import_sha: str | None
    case_confirmed: bool
    candidates: list[UnitCandidate] = Field(description="All four units; none preselected")
    unit: Unit | None
    unit_pending: bool = Field(description="Stated; the mm scan is being made")
    unit_confirmed: bool = Field(description="The mm scan exists; geometry steps may use it")
    unit_confirmed_by: str | None
    unit_confirmed_at: datetime | None
    job_id: str | None
    mm_sha: str | None


class ConfirmUnitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: Unit = Field(description="The technician's statement of the file's unit")


@router.get("/{scan_id}/unit", response_model=ScanUnit,
            responses={404: {"model": ErrorResponse, "description": "No such scan"}})  # fmt: skip
def get_unit(
    scan_id: ScanId,
    who: Annotated[Requester, Depends(ActionCheck("FN-CAS-02"))],
    may_access: CaseAccessCheck,
    conn: Db,
) -> dict[str, Any]:
    view = unit_view(conn, scan_id)
    if not may_access(who, view["case_id"]):
        raise ApiError("ROLE_FORBIDDEN")
    return view


@router.post(
    "/{scan_id}/confirm-unit",
    response_model=ScanUnit,
    status_code=202,
    responses={
        **IDEMPOTENT_RESPONSES,
        404: {"model": ErrorResponse, "description": "No such scan"},
        409: {"model": ErrorResponse,
              "description": "CASE_ASSOC_NOT_CONFIRMED, ILLEGAL_STATE, CASE_ARCHIVED"},
    },
)  # fmt: skip
def post_confirm_unit(
    scan_id: ScanId,
    body: ConfirmUnitRequest,
    who: Annotated[Requester, Depends(ActionCheck("FN-SCN-04"))],
    idem: IdempotentRequest,
    conn: Db,
    now: Clock,
) -> Response:
    return idem.run(conn, lambda: confirm_unit(conn, who, scan_id, body.unit, now=now()),
                    response_model=ScanUnit, status_code=202)  # fmt: skip
