// FN-UIX-05 region selection, resolved by the server (TSK-UIX-05-U; FR-020, FR-050, FR-179).
//
// POST /api/v1/cases/{case_id}/artifacts/{sha}/selection
//      {mode: "polygon", polygon: [[x, y], ...] (NDC), view_projection: [16, row-major]}
//   -> 202 {job_id, href}; the uix.select.v1 job's report gives face_ids (ascending, the
//      full-resolution mesh's), selected and mesh_faces.
// The mesh must be a full-resolution mesh artifact of the case, never a display LOD (404
// otherwise). Selecting changes nothing and writes no audit event; the op that uses the face ids
// is recorded by its own function. An empty selection is a valid answer.
import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { DEFAULT_POLL_MS, fetchJobStatus } from "./jobStatus";
import type { Ndc } from "./viewer/regionSelect";

export type Resolved = { faceIds: number[]; meshFaces: number | null };

export type StrokeAnswer =
  | { kind: "ok"; value: Resolved }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "failed"; code: string | null; message: string | null }
  | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

const wait = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

/** Queue one polygon stroke and wait for the server's full-resolution face ids. */
export async function resolveStroke(
  client: JudeClient,
  caseId: string,
  sha: string,
  stroke: { polygon: readonly Ndc[]; viewProjection: readonly number[] },
  idempotencyKey: string,
  pollMs = DEFAULT_POLL_MS,
): Promise<StrokeAnswer> {
  let jobId: string;
  try {
    const { data, error } = await client.POST("/api/v1/cases/{case_id}/artifacts/{sha}/selection", {
      params: { path: { case_id: caseId, sha }, header: { "Idempotency-Key": idempotencyKey } },
      body: {
        mode: "polygon",
        polygon: stroke.polygon.map(([x, y]) => [x, y] as [number, number]),
        view_projection: [...stroke.viewProjection],
      },
    });
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
    if (!data) return { kind: "unavailable" };
    jobId = data.job_id;
  } catch {
    return { kind: "unavailable" };
  }
  for (;;) {
    const answer = await fetchJobStatus(client, jobId);
    if (answer.kind === "refused") return { kind: "refused", error: answer.error };
    if (answer.kind === "unavailable") return { kind: "unavailable" };
    const job = answer.job;
    if (job.status === "succeeded" && job.result?.status === "ok") {
      const report = job.result.report;
      const ids = Array.isArray(report.face_ids) ? (report.face_ids as number[]) : [];
      const total = typeof report.mesh_faces === "number" ? report.mesh_faces : null;
      return { kind: "ok", value: { faceIds: ids, meshFaces: total } };
    }
    if (job.status === "succeeded" || job.status === "failed") {
      return {
        kind: "failed",
        code: job.error_code ?? job.result?.reason_code ?? null,
        message: job.message_ru,
      };
    }
    await wait(pollMs);
  }
}
