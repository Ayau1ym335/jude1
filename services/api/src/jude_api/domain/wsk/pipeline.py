"""XC-WSK-01 walking skeleton, domain side (IDR-31; test environment only).

Phantom STL -> parse job -> mm -> test-only frame -> closure -> validity -> hash-bound minimal
approval -> STL export + re-import -> download, through every layer: API transaction, job queue,
sandboxed worker, blob store, completion handler, audit chain, and the viewer's display LOD.

What is real and what is a fixture:
- **real:** the case, scan, frame, design, design version (with its state machine), operation
  log, validity report, approval bound to (version, geometry_sha), export record, artifacts,
  jobs and audit events; every kernel op;
- **test-only fixtures** (``test_config.json``, a ``test_only`` configuration version): the
  unit, face cap, frame matrix (no landmarks yet), base plane and extension, work budgets,
  export frame, statement texts, the approval checklist, an empty measurement set and a
  synthetic prescription file. FN-CFG-07 keeps them out of production, and migration 0009
  refuses to release any export made under them.

Audit events (one per state change; each completion writes exactly one): case.created and
scan.uploaded when a run starts; design.regenerated or design.regeneration_failed when the
prepare job completes; design.approved; export.created or export.failed.
"""

from collections.abc import Mapping
from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any, Final
import uuid

import psycopg
from psycopg.types.json import Jsonb

from jude_api.domain.cas.cases import new_case_id
from jude_api.domain.rev.states import Event, Status
from jude_api.domain.rev.versions import transition
from jude_api.platform import aud
from jude_api.platform.blb import BlobStore, put_blob
from jude_api.platform.completion import FinishedJob
from jude_api.platform.errors import ApiError
from jude_api.platform.iam import Requester
from jude_api.platform.job import EnqueuedJob, JobType, enqueue

TEST_CONFIG: Final[dict[str, Any]] = json.loads(
    Path(__file__).with_name("test_config.json").read_text(encoding="utf-8")
)
PREPARE: Final = JobType("wsk.prepare.v1", idempotent=True)
EXPORT: Final = JobType("wsk.export.v1", idempotent=True)
SYNTHETIC_PRESCRIPTION: Final = (
    b"%PDF-1.4\n% XC-WSK-01 test_only synthetic prescription placeholder. Not a document.\n"
)
NO_LANDMARKS_SHA: Final = hashlib.sha256(b"test_only:no-landmark-set").hexdigest()

if TEST_CONFIG.get("test_only") is not True:  # pragma: no cover - guards the fixture file
    raise RuntimeError("the walking-skeleton configuration must carry test_only")


def ensure_test_config(conn: psycopg.Connection[Any], user_id: uuid.UUID) -> int:
    """The test_only configuration version holding TEST_CONFIG, created once."""
    row = conn.execute(
        "SELECT version FROM governance.config_version WHERE test_only AND document = %s",
        (Jsonb(TEST_CONFIG),),
    ).fetchone()
    if row is not None:
        return int(row[0])
    conn.execute("LOCK TABLE governance.config_version IN SHARE ROW EXCLUSIVE MODE")
    row = conn.execute(
        """
        INSERT INTO governance.config_version
               (version, document, test_only, state, controlled, comment, published_by)
        SELECT coalesce(max(version), 0) + 1, %s, true, 'published', false,
               'XC-WSK-01 walking skeleton (test_only)', %s
          FROM governance.config_version
        RETURNING version
        """,
        (Jsonb(TEST_CONFIG), user_id),
    ).fetchone()
    assert row is not None  # noqa: S101 - INSERT ... RETURNING
    return int(row[0])


def _artifact(
    conn: psycopg.Connection[Any],
    case_id: str,
    sha: str,
    kind: str,
    bucket: str,
    size: int,
    *,
    frame: str | None = None,
    parents: list[str] | None = None,
    stats: Mapping[str, Any] | None = None,
    display_only: bool = False,
    lib_versions: Mapping[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units, stats,
                                   lib_versions, display_only, bucket, size_bytes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (case_id, sha256) DO NOTHING
        """,
        (
            case_id,
            sha,
            kind,
            parents or [],
            frame,
            ("file" if frame == "F_file" else "mm") if frame else None,
            None if stats is None else Jsonb(dict(stats)),
            None if lib_versions is None else Jsonb(dict(lib_versions)),
            display_only,
            bucket,
            size,
        ),
    )


def start_run(
    conn: psycopg.Connection[Any], who: Requester, store: BlobStore, data: bytes
) -> dict[str, Any]:
    """Create a test case with the uploaded phantom and queue the prepare job."""
    if not data:
        raise ApiError("FILE_EMPTY")
    case_id = new_case_id()
    conn.execute(
        """INSERT INTO clinical."case" (case_id, status, created_by) VALUES (%s, 'active', %s)""",
        (case_id, who.user_id),
    )
    sha = put_blob(store, data, bucket="scans")
    _artifact(conn, case_id, sha, "scan_original", "scans", len(data))
    scan = conn.execute(
        """
        INSERT INTO geometry.scan (case_id, status, original_sha, file_name, size_bytes,
                                   uploaded_by)
        VALUES (%s, 'uploaded', %s, 'phantom.stl', %s, %s) RETURNING id
        """,
        (case_id, sha, len(data), who.user_id),
    ).fetchone()
    assert scan is not None  # noqa: S101
    config_version = ensure_test_config(conn, who.user_id)
    fixture = TEST_CONFIG["frame_fixture"]
    frame = conn.execute(
        """
        INSERT INTO geometry.frame (scan_id, from_frame, to_frame, matrix, det, provenance,
                                    created_by)
        VALUES (%s, 'F_scan', 'F_anat', %s, 1.0, %s, %s) RETURNING id
        """,
        (
            scan[0],
            fixture["matrix"],
            Jsonb({"test_only": True, "definition_ref": fixture["definition_ref"]}),
            who.user_id,
        ),
    ).fetchone()
    assert frame is not None  # noqa: S101
    base = TEST_CONFIG["positive_base"]
    params = {
        "unit": TEST_CONFIG["scan_import"]["unit"],
        "max_faces": TEST_CONFIG["scan_import"]["max_faces"],
        "frame_matrix": fixture["matrix"],
        "frame_id": str(frame[0]),
        "config_version": config_version,
        "base_point": base["base_point"],
        "base_normal": base["base_normal"],
        "extension_mm": base["extension_mm"],
        "max_pairs": TEST_CONFIG["self_intersection"]["max_pairs"],
        "display_faces": TEST_CONFIG["display"]["faces"],
    }
    job = enqueue(
        conn, PREPARE, inputs=[sha], params=params, requested_by=who.user_id, case_id=case_id
    )
    for event_type, object_type, object_id in (
        ("case.created", "case", case_id),
        ("scan.uploaded", "scan", str(scan[0])),
    ):
        aud.append(
            conn,
            aud.AuditEvent(
                event_type,
                who.user_id,
                who.role,
                object_type=object_type,
                object_id=object_id,
                case_id=case_id,
                ui_session_id=who.ui_session_id,
            ),
        )
    return {"case_id": case_id, "scan_id": str(scan[0]), "job_id": str(job.job_id)}


class PrepareCompletion:
    """FN-JOB-04 handler of wsk.prepare.v1: the saved design version and its artifacts."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        return True  # a run has one prepare job; nothing can supersede it

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - start_run sets it
        params = job.payload["params"]
        if job.status == "failed" or job.result is None:
            return aud.AuditEvent(
                "design.regeneration_failed",
                job.requested_by,
                None,
                object_type="job",
                object_id=str(job.id),
                case_id=case_id,
                summary_after={"reason": job.error_code},
            )
        result, report = job.result, job.result["report"]
        blobs = result["output_blobs"]
        scan = conn.execute(
            "SELECT id FROM geometry.scan WHERE case_id = %s AND original_sha = %s",
            (case_id, job.payload["inputs"][0]),
        ).fetchone()
        assert scan is not None  # noqa: S101
        mm, pos, lod = blobs["scan_mm"], blobs["positive"], blobs["display_lod"]
        imported = blobs["scan_original"]  # the parsed F_file mesh (as FN-SCN-02 records it)
        _artifact(
            conn,
            case_id,
            imported["sha256"],
            "scan_original",
            "artifacts",
            imported["size_bytes"],
            frame="F_file",
            parents=[job.payload["inputs"][0]],
        )
        _artifact(
            conn,
            case_id,
            mm["sha256"],
            "scan_mm",
            "artifacts",  # derived, as FN-SCN-04 records it; the worker stores it there
            mm["size_bytes"],
            frame="F_scan",
            parents=[job.payload["inputs"][0]],
        )
        _artifact(
            conn,
            case_id,
            pos["sha256"],
            "positive",
            "artifacts",
            pos["size_bytes"],
            frame="F_anat",
            parents=[mm["sha256"]],
            stats={
                "geometry_sha256": report["geometry_sha256"],
                "faces": report["faces"]["positive"],
            },
            lib_versions=result.get("lib_versions"),
        )
        _artifact(
            conn,
            case_id,
            lod["sha256"],
            "display_lod",
            "artifacts",
            lod["size_bytes"],
            frame="F_anat",
            parents=[pos["sha256"]],
            stats=report["display_lod"],
            display_only=True,
        )
        design = conn.execute(
            """INSERT INTO geometry.design (case_id, scan_id, frame_id, created_by)
               VALUES (%s, %s, %s, %s) RETURNING id""",
            (case_id, scan[0], params["frame_id"], job.requested_by),
        ).fetchone()
        assert design is not None  # noqa: S101
        version = conn.execute(
            """
            INSERT INTO geometry.design_version
                   (design_id, number, status, scan_sha, frame_id, config_version, params_sha,
                    geometry_sha, kernel_version, kernel_image_digest, created_by)
            VALUES (%s, 1, 'draft', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (
                design[0],
                mm["sha256"],
                params["frame_id"],
                params["config_version"],
                report["params_sha256"],
                report["geometry_sha256"],
                result["kernel_version"],
                result["image_digest"],
                job.requested_by,
            ),
        ).fetchone()
        assert version is not None  # noqa: S101
        for op in report["operations"]:
            conn.execute(
                """
                INSERT INTO geometry.operation (design_version_id, seq, type, op_version, params,
                                                enabled, status, report, created_by)
                VALUES (%s, %s, %s, %s, %s, true, 'ok', %s, %s)
                """,
                (
                    version[0],
                    op["seq"],
                    op["type"],
                    op["op_version"],
                    Jsonb(op["params"]),
                    Jsonb(op["report"]),
                    job.requested_by,
                ),
            )
        validity = report["operations"][-1]["report"]["validity"]
        conn.execute(
            """
            INSERT INTO geometry.validity_report (geometry_sha, kernel_version, checks, passed)
            VALUES (%s, %s, %s, %s) ON CONFLICT (geometry_sha, kernel_version) DO NOTHING
            """,
            (
                report["geometry_sha256"],
                result["kernel_version"],
                Jsonb(validity["checks"]),
                validity["passed"],
            ),
        )
        transition(conn, version[0], Event.SAVE)
        conn.execute(
            "UPDATE geometry.scan SET status = 'parsed', import_sha = %s, file_format = %s"
            " WHERE id = %s",
            (imported["sha256"], report.get("format"), scan[0]),
        )
        return aud.AuditEvent(
            "design.regenerated",
            job.requested_by,
            None,
            object_type="design_version",
            object_id=str(version[0]),
            object_version=1,
            case_id=case_id,
            summary_after={"geometry_sha": report["geometry_sha256"]},
        )


def _version(conn: psycopg.Connection[Any], version_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT v.id, v.number, v.status, v.geometry_sha, v.params_sha, v.scan_sha, v.frame_id,
               v.config_version, d.case_id, c.test_only
          FROM geometry.design_version v
          JOIN geometry.design d ON d.id = v.design_id
          JOIN governance.config_version c ON c.version = v.config_version
         WHERE v.id = %s
        """,
        (version_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    keys = (
        "id",
        "number",
        "status",
        "geometry_sha",
        "params_sha",
        "scan_sha",
        "frame_id",
        "config_version",
        "case_id",
        "test_only",
    )
    return dict(zip(keys, row, strict=True))


def approve(conn: psycopg.Connection[Any], who: Requester, version_id: uuid.UUID) -> dict[str, Any]:
    """Minimal approval bound to (version, geometry_sha), under the test_only configuration."""
    v = _version(conn, version_id)
    if not v["test_only"]:
        raise ApiError("TEST_ONLY_VALUE")  # this route only approves test-only work
    if Status(v["status"]) is not Status.SAVED:
        raise ApiError("ILLEGAL_STATE")
    passed = conn.execute(
        "SELECT passed FROM geometry.validity_report WHERE geometry_sha = %s",
        (v["geometry_sha"],),
    ).fetchone()
    if passed is None or not passed[0]:
        raise ApiError("VALIDITY_FAILED")
    transition(conn, v["id"], Event.REVIEW_PASSED)
    mset = conn.execute(
        """
        INSERT INTO geometry.measurement_set (frame_id, config_version, landmark_set_sha,
                                              source_mesh_sha, software_version, created_by)
        VALUES (%s, %s, %s, %s, 'test_only', %s) RETURNING id
        """,
        (v["frame_id"], v["config_version"], NO_LANDMARKS_SHA, v["scan_sha"], who.user_id),
    ).fetchone()
    assert mset is not None  # noqa: S101
    prescription_sha = hashlib.sha256(SYNTHETIC_PRESCRIPTION).hexdigest()
    conn.execute(
        """
        INSERT INTO clinical.prescription (case_id, file_sha, file_name, mime, size_bytes,
                                           label, attached_by)
        VALUES (%s, %s, 'test_only.pdf', 'application/pdf', %s, 'test_only', %s)
        """,
        (v["case_id"], prescription_sha, len(SYNTHETIC_PRESCRIPTION), who.user_id),
    )
    cfg = TEST_CONFIG["approval"]
    authored = conn.execute(
        "SELECT bool_or(created_by = %s) FROM geometry.operation WHERE design_version_id = %s",
        (who.user_id, v["id"]),
    ).fetchone()
    approval = conn.execute(
        """
        INSERT INTO governance.approval
               (design_version_id, geometry_sha, params_sha, scan_sha, measurement_set_id,
                prescription_sha, checklist_version, checklist_answers, config_version,
                self_approval, statement_text, approver_id, approver_role)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id, at_utc
        """,
        (
            v["id"],
            v["geometry_sha"],
            v["params_sha"],
            v["scan_sha"],
            mset[0],
            prescription_sha,
            cfg["checklist_version"],
            Jsonb({"test_only": True}),
            v["config_version"],
            bool(authored and authored[0]),
            cfg["statement_text"],
            who.user_id,
            who.role,
        ),
    ).fetchone()
    assert approval is not None  # noqa: S101
    transition(conn, v["id"], Event.APPROVE)
    aud.append(
        conn,
        aud.AuditEvent(
            "design.approved",
            who.user_id,
            who.role,
            object_type="design_version",
            object_id=str(v["id"]),
            object_version=v["number"],
            case_id=v["case_id"],
            ui_session_id=who.ui_session_id,
            summary_after={"geometry_sha": v["geometry_sha"], "test_only": True},
        ),
    )
    return {
        "approval_id": str(approval[0]),
        "design_version_id": str(v["id"]),
        "geometry_sha": v["geometry_sha"],
    }


def request_export(
    conn: psycopg.Connection[Any], who: Requester, approval_id: uuid.UUID, now: datetime
) -> EnqueuedJob:
    """Queue the export of an approved test-only version (its positive, as approved)."""
    row = conn.execute(
        """SELECT design_version_id, geometry_sha, params_sha, at_utc, reapproval_required
             FROM governance.approval WHERE id = %s""",
        (approval_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    if row[4]:
        raise ApiError("REAPPROVAL_REQUIRED")  # export gate E4 (FR-141), as FN-EXP-01
    v = _version(conn, row[0])
    if not v["test_only"]:
        raise ApiError("TEST_ONLY_VALUE")
    if Status(v["status"]) is not Status.APPROVED or row[1] != v["geometry_sha"]:
        raise ApiError("ILLEGAL_STATE")  # an approval binds (version, geometry_sha)
    positive = conn.execute(
        """SELECT sha256 FROM data.artifact
            WHERE case_id = %s AND kind = 'positive' AND stats ->> 'geometry_sha256' = %s""",
        (v["case_id"], v["geometry_sha"]),
    ).fetchone()
    scan = conn.execute(
        "SELECT s.original_sha FROM geometry.frame f JOIN geometry.scan s ON s.id = f.scan_id"
        " WHERE f.id = %s",
        (v["frame_id"],),
    ).fetchone()
    if positive is None or scan is None:
        raise ApiError("NOT_FOUND")
    ops = conn.execute(
        """SELECT seq, type, op_version, params FROM geometry.operation
            WHERE design_version_id = %s AND type <> 'units.to_mm' ORDER BY seq""",
        (v["id"],),
    ).fetchall()
    exp = TEST_CONFIG["export"]
    manifest = {
        "case_id": v["case_id"],
        "design_version_id": str(v["id"]),
        "design_version_number": v["number"],
        "stl_name": f"{v['case_id']}_v{v['number']}.stl",
        "frame_definition_ref": exp["frame_definition_ref"],
        "config_version": v["config_version"],
        "source_scan_sha256": scan[0],
        "operations": [
            {
                "seq": s,
                "type": t,
                "op_version": ov,
                "category": None,
                "name": None,
                "params": p,
                "positive_surface": "unchanged",
            }  # closure: IDR-01
            for s, t, ov, p in ops
        ],
        "approval": {
            "approval_id": str(approval_id),
            "geometry_sha256": row[1],
            "params_sha256": row[2],
            "approved_at_utc": row[3].strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "software_build": exp["software_build"],
        "created_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "intended_use_statement": TEST_CONFIG["intended_use_statement"],
    }
    params = {
        "export_frame_matrix": exp["matrix"],
        "header": {
            "build": exp["software_build"],
            "design_ref": v["case_id"],
            "version": v["number"],
        },
        "manifest": manifest,
        "approval_id": str(approval_id),
    }
    return enqueue(
        conn,
        EXPORT,
        inputs=[positive[0]],
        params=params,
        requested_by=who.user_id,
        case_id=v["case_id"],
    )


class ExportCompletion:
    """FN-JOB-04 handler of wsk.export.v1: the export record (never released) and its files."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        return True

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        case_id = job.case_id
        assert case_id is not None  # noqa: S101
        params = job.payload["params"]
        version_id = params["manifest"]["design_version_id"]
        if job.status == "failed" or job.result is None:
            return aud.AuditEvent(
                "export.failed",
                job.requested_by,
                None,
                object_type="design_version",
                object_id=version_id,
                case_id=case_id,
                summary_after={"reason": job.error_code},
            )
        report, blobs = job.result["report"], job.result["output_blobs"]
        stl, manifest = blobs["export_stl"], blobs["manifest"]
        positive = job.payload["inputs"][0]
        _artifact(
            conn,
            case_id,
            stl["sha256"],
            "export_stl",
            "exports",
            stl["size_bytes"],
            frame="F_export",
            parents=[positive],
        )
        _artifact(
            conn,
            case_id,
            manifest["sha256"],
            "manifest",
            "exports",
            manifest["size_bytes"],
            parents=[stl["sha256"]],
        )
        check = report["reimport_check"]
        row = conn.execute(
            """
            INSERT INTO governance.export
                   (design_version_id, approval_id, stl_sha, manifest_sha, export_frame,
                    reimport_passed, reimport_max_dev_mm, reimport_tolerance_mm, released,
                    created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, false, %s) RETURNING id
            """,
            (
                version_id,
                params["approval_id"],
                stl["sha256"],
                manifest["sha256"],
                report["export_frame_matrix"],
                check["passed"],
                check["max_vertex_deviation_mm"],
                check["tolerance_mm"],
                job.requested_by,
            ),
        ).fetchone()
        assert row is not None  # noqa: S101
        return aud.AuditEvent(
            "export.created",
            job.requested_by,
            None,
            object_type="export",
            object_id=str(row[0]),
            case_id=case_id,
            summary_after={"stl_sha": stl["sha256"], "released": False, "test_only": True},
        )


def run_summary(conn: psycopg.Connection[Any], case_id: str) -> dict[str, Any]:
    """Where a run is: its scan, version, positive, display LOD, approval and export."""
    scan = conn.execute(
        "SELECT id, status, original_sha FROM geometry.scan WHERE case_id = %s", (case_id,)
    ).fetchone()
    if scan is None:
        raise ApiError("NOT_FOUND")
    version = conn.execute(
        """SELECT v.id, v.number, v.status, v.geometry_sha FROM geometry.design_version v
             JOIN geometry.design d ON d.id = v.design_id WHERE d.case_id = %s
            ORDER BY v.number DESC LIMIT 1""",
        (case_id,),
    ).fetchone()
    artifacts = dict(
        conn.execute(
            "SELECT kind, sha256 FROM data.artifact WHERE case_id = %s AND kind IN"
            " ('scan_mm', 'positive', 'display_lod', 'export_stl', 'manifest')",
            (case_id,),
        ).fetchall()
    )
    approval = export = None
    if version is not None:
        a = conn.execute(
            "SELECT id FROM governance.approval WHERE design_version_id = %s", (version[0],)
        ).fetchone()
        approval = None if a is None else str(a[0])
        e = conn.execute(
            """SELECT stl_sha, manifest_sha, reimport_passed, reimport_max_dev_mm,
                      reimport_tolerance_mm, released
                 FROM governance.export WHERE design_version_id = %s""",
            (version[0],),
        ).fetchone()
        if e is not None:
            keys = (
                "stl_sha",
                "manifest_sha",
                "reimport_passed",
                "reimport_max_dev_mm",
                "reimport_tolerance_mm",
                "released",
            )
            export = dict(zip(keys, e, strict=True))
    return {
        "case_id": case_id,
        "scan": {"id": str(scan[0]), "status": scan[1], "original_sha": scan[2]},
        "version": None
        if version is None
        else {
            "id": str(version[0]),
            "number": version[1],
            "status": version[2],
            "geometry_sha": version[3],
        },
        "artifacts": artifacts,
        "approval_id": approval,
        "export": export,
    }
