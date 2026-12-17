// FN-SCN-05 integrity report, client side (TSK-SCN-05-U; FR-013, FR-171, UR-08; IDR-22).
//
// GET /api/v1/scans/{scan_id}/integrity-report answers the scan's current report and its state:
//   none      the scan is not in mm yet (FN-SCN-04 comes first)
//   pending   the scan.integrity.v1 job is queued or running (job_id)
//   reported  the metrics (FN-KVL-01..06) with the kernel version
//   failed    no report, with the reason code (e.g. SELF_INTERSECTION_TIMEOUT when the work
//             budget was exceeded, PARAM_NOT_SET when the deployment has not set it); a failed
//             report is never shown as zeros.
// The counts are geometry facts, not an assessment: what they mean for the case is decided by
// the configured quality gate (FN-SCN-06), never here.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type IntegrityView = components["schemas"]["IntegrityView"];

export type Loaded =
  | { kind: "loading" }
  | { kind: "ok"; value: IntegrityView }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

export async function fetchIntegrity(client: JudeClient, scanId: string): Promise<Loaded> {
  try {
    const { data, error } = await client.GET("/api/v1/scans/{scan_id}/integrity-report", {
      params: { path: { scan_id: scanId } },
    });
    if (data) return { kind: "ok", value: data };
    if (error && typeof error === "object" && "error" in error) {
      return { kind: "refused", error: error as ErrorResponse };
    }
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

/** The counts of the report, in the order shown (FN-SCN-05 output). */
export const COUNTS = [
  "triangles",
  "vertices",
  "components",
  "boundary_loops",
  "non_manifold_edges",
  "non_manifold_vertices",
  "isolated_vertices",
  "degenerate_faces",
  "inconsistent_edges",
  "self_intersecting_pairs",
  "euler_characteristic",
] as const;

/** Yes/no facts of the report. */
export const FLAGS = ["watertight", "orientation_consistent"] as const;
