"""FN-SCN-02 step 5: the completion handler of ``scan.parse.v1`` (TSK-SCN-02-J; FN-JOB-04).

Runs in the API when the parse job has finished, in one transaction with exactly one audit
event (FN-JOB-04):

- **parsed** (the job succeeded): the parsed mesh is registered as a ``scan_original`` artifact
  (bucket ``artifacts``, frame F_file, units ``file``: the file's own units until FN-SCN-04),
  whose parent is the uploaded file and whose stats are the import report; the scan gets
  status ``parsed``, its import_sha, file format and report.
- **rejected** (the job failed with a code): status ``rejected`` and the code. No derived
  object is created. A refused file (FILE_UNREADABLE, FILE_EMPTY, FACE_LIMIT,
  NON_FINITE_COORDINATES, UNSUPPORTED_TYPE) is the usual reason; an infrastructure failure
  (JOB_RESOURCE_LIMIT, JOB_LEASE_EXPIRED, BLOB_MISSING, ...) is recorded the same way, so a
  scan never stays ``uploaded`` silently.

Both outcomes emit ``scan.parsed`` with ``outcome`` (parsed / rejected), so the log has one
event per parse. The result applies only while the scan is still ``uploaded``
(``inputs_current``); a re-run after that is discarded as superseded.
"""

from typing import Any, Final

import psycopg
from psycopg.types.json import Jsonb

from jude_api.domain.scn.upload import PARSE
from jude_api.platform import aud
from jude_api.platform.completion import FinishedJob

OUTPUT: Final = "scan_original"


class ParseCompletion:
    """FN-JOB-04 handler of scan.parse.v1."""

    def inputs_current(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> bool:
        row = conn.execute(
            "SELECT status FROM geometry.scan WHERE id = %s FOR UPDATE",
            (job.payload["params"]["scan_id"],),
        ).fetchone()
        return row is not None and row[0] == "uploaded"

    def apply(self, job: FinishedJob, conn: psycopg.Connection[Any]) -> aud.AuditEvent:
        scan_id = job.payload["params"]["scan_id"]
        (original,) = job.payload["inputs"]
        case_id = job.case_id
        assert case_id is not None  # noqa: S101 - the upload sets it

        def event(summary: dict[str, Any]) -> aud.AuditEvent:
            return aud.AuditEvent("scan.parsed", job.requested_by, None, object_type="scan",
                                  object_id=str(scan_id), case_id=case_id,
                                  summary_after=summary)  # fmt: skip

        if job.status == "failed" or job.result is None:
            reason = job.error_code or "FILE_UNREADABLE"
            conn.execute(
                "UPDATE geometry.scan SET status = 'rejected', reject_reason = %s WHERE id = %s",
                (reason, scan_id),
            )
            return event({"outcome": "rejected", "reason": reason})

        report = dict(job.result["report"])
        blob = job.result["output_blobs"][OUTPUT]
        conn.execute(
            """
            INSERT INTO data.artifact (case_id, sha256, kind, parent_shas, frame, units, stats,
                                       lib_versions, display_only, bucket, size_bytes)
            VALUES (%s, %s, 'scan_original', %s, 'F_file', 'file', %s, %s, false, 'artifacts',
                    %s)
            ON CONFLICT (case_id, sha256) DO NOTHING
            """,
            (case_id, blob["sha256"], [original], Jsonb(report),
             Jsonb(job.result.get("lib_versions", {})), blob["size_bytes"]),
        )  # fmt: skip
        conn.execute(
            """
            UPDATE geometry.scan
               SET status = 'parsed', import_sha = %s, file_format = %s, import_report = %s
             WHERE id = %s
            """,
            (blob["sha256"], report.get("format"), Jsonb(report), scan_id),
        )
        return event({"outcome": "parsed", "import_sha": blob["sha256"],
                      "format": report.get("format"), "n_vertices": report.get("n_vertices"),
                      "n_faces": report.get("n_faces"),
                      "polygons_triangulated": report.get("polygons_triangulated", 0)})  # fmt: skip


def completion_handlers() -> dict[str, Any]:
    return {PARSE.name: ParseCompletion()}
