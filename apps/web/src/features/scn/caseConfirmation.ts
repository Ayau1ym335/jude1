// FN-SCN-03 confirm scan-to-case association, client side (TSK-SCN-03-U; FR-170, R-37).
//
// Before anything is built on a scan, the technician checks that it belongs to this case:
// GET /api/v1/scans/{id}/case-confirmation shows the case ID, clinic reference, the uploaded
// file's name and time and the scan's status; POST .../confirm-case {confirm: true} records the
// statement once (a second confirmation answers with the first). Until then, landmarks,
// measurement and design refuse the scan with CASE_ASSOC_NOT_CONFIRMED.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type CaseConfirmation = components["schemas"]["CaseConfirmation"];

export type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ok"; value: T }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function fetchConfirmation(
  client: JudeClient,
  scanId: string,
): Promise<Loaded<CaseConfirmation>> {
  try {
    const { data, error } = await client.GET("/api/v1/scans/{scan_id}/case-confirmation", {
      params: { path: { scan_id: scanId } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export async function confirmCase(
  client: JudeClient,
  scanId: string,
  idempotencyKey: string,
): Promise<Loaded<CaseConfirmation>> {
  try {
    const { data, error } = await client.POST("/api/v1/scans/{scan_id}/confirm-case", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": idempotencyKey } },
      body: { confirm: true },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}
