// FN-CAS-06 attach prescription document, client side (TSK-CAS-06-U; FR-164, DATA-10, IDR-29).
//
// The physician's prescription file (PDF, JPEG or PNG) is uploaded to the case as it is: the
// body is the file's bytes (application/octet-stream), its name and an optional label travel in
// the query. The server detects the type from the content, stores the file unmodified with its
// SHA-256 and reads nothing out of it. The browser only spares the user an upload the server
// would refuse anyway: an empty file, or one over the 20 MiB limit (IDR-29).
//
// Exactly once: each chosen file gets its own Idempotency-Key, kept when the upload is retried.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type Prescription = components["schemas"]["Prescription"];
export type Prescriptions = components["schemas"]["Prescriptions"];

export const MAX_BYTES = 20 * 1024 * 1024; // IDR-29 (provisional); the server enforces it
export const LABEL_MAX = 120;
export const ACCEPT = "application/pdf,image/jpeg,image/png,.pdf,.jpg,.jpeg,.png";

export type Result<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

/** FN-CAS-07: where the browser views (inline) or downloads (attachment) a prescription file.
 *  The server checks the case scope, logs each access (prescription.read) before sending a
 *  byte, and names the file J-xxxxxxxx_prescription_<n>.<ext>, never the uploaded name. */
export function fileHref(id: string, disposition: "inline" | "attachment"): string {
  const path = `/api/v1/prescriptions/${encodeURIComponent(id)}/file`;
  return disposition === "inline" ? `${path}?disposition=inline` : path;
}

export async function listPrescriptions(
  client: JudeClient,
  caseId: string,
): Promise<Result<Prescriptions>> {
  try {
    const { data, error } = await client.GET("/api/v1/cases/{case_id}/prescriptions", {
      params: { path: { case_id: caseId } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export async function attachPrescription(
  client: JudeClient,
  caseId: string,
  file: Blob,
  fileName: string,
  label: string,
  idempotencyKey: string,
): Promise<Result<Prescription>> {
  const trimmed = label.trim();
  try {
    const { data, error } = await client.POST("/api/v1/cases/{case_id}/prescriptions", {
      params: {
        path: { case_id: caseId },
        query: { file_name: fileName, ...(trimmed === "" ? {} : { label: trimmed }) },
        header: { "Idempotency-Key": idempotencyKey },
      },
      body: file as unknown as string, // the file's bytes, sent as they are
      bodySerializer: (body: unknown) => body as BodyInit,
      headers: { "Content-Type": "application/octet-stream" },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}
