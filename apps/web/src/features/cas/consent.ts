// FN-CAS-04 consent reference, client side (TSK-CAS-04-U; SEC-12, DATA-14).
//
// The consent document stays outside Jude; the case keeps its reference: the document ID, the
// date on the document and the scopes it covers. Every change is a new version; the newest is
// current. "care" makes the case eligible for scan upload (else the upload is refused with
// CONSENT_REF_MISSING, FN-SCN-01).
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type ConsentHistory = components["schemas"]["ConsentHistory"];
export type ConsentVersion = components["schemas"]["ConsentVersion"];

/** Exactly the enumerated scopes, in their enumeration order (FN-CAS-04). */
export const SCOPES = ["care", "internal_qa", "model_development", "external_sharing"] as const;
export type Scope = (typeof SCOPES)[number];
export const UPLOAD_SCOPE: Scope = "care";
export const DOCUMENT_ID_MAX = 64;

export type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ok"; value: T }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function fetchConsent(
  client: JudeClient,
  caseId: string,
): Promise<Loaded<ConsentHistory>> {
  try {
    const { data, error } = await client.GET("/api/v1/cases/{case_id}/consent-ref", {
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

export type ConsentInput = { documentId: string; date: string; scopes: readonly Scope[] };

export async function recordConsent(
  client: JudeClient,
  caseId: string,
  input: ConsentInput,
  idempotencyKey: string,
): Promise<Loaded<ConsentVersion>> {
  try {
    const { data, error } = await client.PUT("/api/v1/cases/{case_id}/consent-ref", {
      params: { path: { case_id: caseId }, header: { "Idempotency-Key": idempotencyKey } },
      body: {
        document_id: input.documentId.trim(),
        date: input.date,
        scopes: SCOPES.filter((s) => input.scopes.includes(s)),
      },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}
