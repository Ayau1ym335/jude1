// The scan's quality gate panel W02, client side (TSK-SCN-10-U): the gate result (FN-SCN-06), the
// override of a warning (FN-SCN-07) and the outcome tag (FN-SCN-10); DATA-17, DATA-22, SAF-05.
//
//   GET  /api/v1/scans/{id}/quality-gate     state, per-metric comparison, the override if any
//   POST /api/v1/scans/{id}/gate-override    {metrics: every warned one, reason, category}
//   GET  /api/v1/scans/{id}/outcome          the tag, who and when (and rescanned details)
//   PUT  /api/v1/scans/{id}/outcome          {tag, category?, superseding_scan_id?}
//   GET  /api/v1/reason-categories            the clinic's categories (CONFIG_NOT_SET while unset)
// Every rule is the server's; writes carry an Idempotency-Key.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type GateView = components["schemas"]["GateView"];
export type Outcome = components["schemas"]["Outcome"];
export type ReasonCategories = components["schemas"]["ReasonCategories"];
export type Tag = NonNullable<Outcome["tag"]>;
export const REASON_MIN_CHARS = 10; // FN-SCN-07 step 2 (the server refuses shorter)
export const REASON_MAX_CHARS = 500;

export type Answer<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

async function answer<T>(call: () => Promise<{ data?: T; error?: unknown }>): Promise<Answer<T>> {
  try {
    const { data, error } = await call();
    if (data) return { kind: "ok", value: data };
    if (error && typeof error === "object" && "error" in error) {
      return { kind: "refused", error: error as ErrorResponse };
    }
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

const scan = (scanId: string) => ({ path: { scan_id: scanId } });

export function fetchGate(client: JudeClient, scanId: string): Promise<Answer<GateView>> {
  return answer(() => client.GET("/api/v1/scans/{scan_id}/quality-gate", { params: scan(scanId) }));
}

export function fetchOutcome(client: JudeClient, scanId: string): Promise<Answer<Outcome>> {
  return answer(() => client.GET("/api/v1/scans/{scan_id}/outcome", { params: scan(scanId) }));
}

export function fetchCategories(client: JudeClient): Promise<Answer<ReasonCategories>> {
  return answer(() => client.GET("/api/v1/reason-categories"));
}

export function overrideWarning(
  client: JudeClient,
  scanId: string,
  body: { metrics: string[]; reason: string; category: string },
  key: string,
): Promise<Answer<unknown>> {
  return answer(() =>
    client.POST("/api/v1/scans/{scan_id}/gate-override", {
      params: { ...scan(scanId), header: { "Idempotency-Key": key } },
      body,
    }),
  );
}

export function tagOutcome(
  client: JudeClient,
  scanId: string,
  body: { tag: Tag; category?: string; superseding_scan_id?: string },
  key: string,
): Promise<Answer<Outcome>> {
  return answer(() =>
    client.PUT("/api/v1/scans/{scan_id}/outcome", {
      params: { ...scan(scanId), header: { "Idempotency-Key": key } },
      body,
    }),
  );
}
