// FN-SCN-01 upload a scan file, client side (TSK-SCN-01-U; FR-010, FR-011, FR-015, SEC-07,
// SEC-12, SEC-17, NFR-03).
//
// POST /api/v1/cases/{case_id}/scans?file_name=…  body: the file's bytes, unchanged
// (application/octet-stream). The server streams it, keeps it byte for byte with its SHA-256
// (FR-011), queues the parse job (FN-SCN-02) and answers 202 {scan_id, job_id, original_sha,
// size_bytes}. The format is decided from the content, never from the name; the name is kept
// for display only. Refusals leave the case unchanged: CASE_ARCHIVED, CONSENT_REF_MISSING,
// REAL_DATA_DISABLED / CONFIG_NOT_SET (FN-CFG-08), FILE_TOO_LARGE (the deployment's cap, not
// known to the browser), FILE_EMPTY.
//
// Exactly once: the Idempotency-Key is bound by the server to the body's SHA-256, so a retry of
// the same file with the same key replays the first answer and never creates a second scan.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type Uploaded = components["schemas"]["Uploaded"];
export const FILE_NAME_MAX = 255; // the server's limit
// The server refuses names with path separators or control characters.
const NAME_OK = /^[^/\\\u0000-\u001f\u007f]+$/;

export type UploadAnswer =
  | { kind: "ok"; value: Uploaded }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

export function nameProblem(name: string): "long" | "characters" | null {
  if (Array.from(name).length > FILE_NAME_MAX) return "long";
  return NAME_OK.test(name) ? null : "characters";
}

export async function uploadScan(
  client: JudeClient,
  caseId: string,
  file: Blob & { name: string },
  idempotencyKey: string,
): Promise<UploadAnswer> {
  try {
    const { data, error } = await client.POST("/api/v1/cases/{case_id}/scans", {
      params: {
        path: { case_id: caseId },
        query: { file_name: file.name },
        header: { "Idempotency-Key": idempotencyKey },
      },
      body: file as unknown as string, // the bytes as they are, never re-encoded
      bodySerializer: (body: unknown) => body as BodyInit,
      headers: { "Content-Type": "application/octet-stream" },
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

/** SHA-256 of the file on this computer, to compare with what the server stored (FR-011). */
export async function localSha256(file: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}
