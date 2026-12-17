// FN-CAS-03 archive case, client side (TSK-CAS-03-U; FR-003).
//
// Nothing is ever deleted: POST /api/v1/cases/{id}/archive (clinic admin) makes the case and
// every object linked to it read-only and keeps them retrievable (the case list with archived
// cases, the case contents). The server refuses while work is still in use (409
// ACTIVE_APPROVAL_IN_USE: an approval without a released export, or a queued or running job).
// There is no un-archive in the MVP.
import type { ErrorResponse, JudeClient } from "@jude/contracts";

export type ArchiveResult =
  | { kind: "archived"; at: string }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

export async function archiveCase(
  client: JudeClient,
  caseId: string,
  idempotencyKey: string,
): Promise<ArchiveResult> {
  try {
    const { data, error } = await client.POST("/api/v1/cases/{case_id}/archive", {
      params: { path: { case_id: caseId }, header: { "Idempotency-Key": idempotencyKey } },
    });
    if (data) return { kind: "archived", at: data.archived_at };
    if (error && typeof error === "object" && "error" in error) {
      return { kind: "refused", error: error as ErrorResponse };
    }
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}
