// FN-CAS-05 secondary-use permission per scan, client side (TSK-CAS-05-U; DATA-14).
//
// Ordered levels not_permitted < internal_qa < model_development < external_sharing; a new scan
// is not_permitted. GET /api/v1/scans/{id}/secondary-use gives the level and its history;
// PUT ... {level, consent_version} (clinic admin) records a change. A level above not_permitted
// names the case's current consent reference, whose scopes must cover the level and every use
// below it (the server refuses otherwise with SCOPE_NOT_COVERED); lowering needs no reference.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type SecondaryUse = components["schemas"]["SecondaryUse"];
export type Level = SecondaryUse["level"];
export const LEVELS: readonly Level[] = [
  "not_permitted",
  "internal_qa",
  "model_development",
  "external_sharing",
];

export type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ok"; value: T }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

async function call<T>(run: () => Promise<{ data?: T; error?: unknown }>): Promise<Loaded<T>> {
  try {
    const { data, error } = await run();
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export function fetchSecondaryUse(
  client: JudeClient,
  scanId: string,
): Promise<Loaded<SecondaryUse>> {
  return call(() =>
    client.GET("/api/v1/scans/{scan_id}/secondary-use", { params: { path: { scan_id: scanId } } }),
  );
}

/** The case's current consent reference version, or null when none is recorded. */
export async function currentConsentVersion(
  client: JudeClient,
  caseId: string,
): Promise<number | null> {
  const answer = await call(() =>
    client.GET("/api/v1/cases/{case_id}/consent-ref", { params: { path: { case_id: caseId } } }),
  );
  return answer.kind === "ok" ? (answer.value.current?.version ?? null) : null;
}

export function setSecondaryUse(
  client: JudeClient,
  scanId: string,
  level: Level,
  consentVersion: number | null,
  idempotencyKey: string,
): Promise<Loaded<SecondaryUse>> {
  return call(() =>
    client.PUT("/api/v1/scans/{scan_id}/secondary-use", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": idempotencyKey } },
      body:
        level === "not_permitted" || consentVersion === null
          ? { level }
          : { level, consent_version: consentVersion },
    }),
  );
}
