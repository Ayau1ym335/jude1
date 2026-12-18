// FN-SCN-11 cleanup operations, client side (TSK-SCN-11-U; FR-020, FR-021, FR-022, FR-023,
// DATA-16).
//
//   GET   /api/v1/scans/{id}/cleanup-ops                   ops, scan_prepared, the replay state
//   POST  /api/v1/scans/{id}/cleanup-ops {type, params}    append an op (technician)
//   PATCH /api/v1/scans/{id}/cleanup-ops/{seq} {enabled}   disable or enable one
//   POST  /api/v1/scans/{id}/cleanup-ops/undo              undo the last op
// Each change is replayed by the server from scan_mm into scan_prepared (scan.cleanup.v1). An op's
// face ids are those of its input, the current scan_prepared; the server refuses a change that
// would alter the input of a later op naming ids (ILLEGAL_STATE), and hole filling and
// decimation in production until their limits exist (TEST_ONLY_VALUE, IDR-25). Writes carry an
// Idempotency-Key.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type CleanupView = components["schemas"]["CleanupView"];
export type CleanupOp = components["schemas"]["CleanupOp"];

export type Answer<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

async function answer<T>(call: () => Promise<{ data?: T; error?: unknown }>): Promise<Answer<T>> {
  try {
    const { data, error } = await call();
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export function fetchCleanup(client: JudeClient, scanId: string): Promise<Answer<CleanupView>> {
  return answer(() =>
    client.GET("/api/v1/scans/{scan_id}/cleanup-ops", { params: { path: { scan_id: scanId } } }),
  );
}

/** Remove faces: ids of the current scan_prepared, ascending and distinct (the op's contract). */
export function removeFaces(
  client: JudeClient,
  scanId: string,
  faceIds: readonly number[],
  key: string,
): Promise<Answer<CleanupView>> {
  const ids = [...new Set(faceIds)].sort((a, b) => a - b);
  return answer(() =>
    client.POST("/api/v1/scans/{scan_id}/cleanup-ops", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": key } },
      body: { type: "cleanup.remove_faces", params: { face_ids: ids } },
    }),
  );
}

export function setEnabled(
  client: JudeClient,
  scanId: string,
  seq: number,
  enabled: boolean,
  key: string,
): Promise<Answer<CleanupView>> {
  return answer(() =>
    client.PATCH("/api/v1/scans/{scan_id}/cleanup-ops/{seq}", {
      params: { path: { scan_id: scanId, seq }, header: { "Idempotency-Key": key } },
      body: { enabled },
    }),
  );
}

export function undoLast(
  client: JudeClient,
  scanId: string,
  key: string,
): Promise<Answer<CleanupView>> {
  return answer(() =>
    client.POST("/api/v1/scans/{scan_id}/cleanup-ops/undo", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": key } },
    }),
  );
}
