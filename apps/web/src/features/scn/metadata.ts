// FN-SCN-09 record and lock scan metadata, client side (TSK-SCN-09-U; DATA-01, FR-181).
//
// The acquisition record of a scan: device, software and version, operator, acquisition date,
// cap, posture and attempts. Every field is a value or an explicit "unknown", never empty
// (DATA-01). PUT /api/v1/scans/{id}/metadata records or replaces it until the scan's first
// measurement locks it (409 METADATA_LOCKED, FR-181); after that a change is a correction of one
// field with a reason (POST .../metadata-corrections), kept beside the original.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type ScanMetadata = components["schemas"]["ScanMetadata"];
export type MetadataValues = components["schemas"]["MetadataValues"];
export type Field = components["schemas"]["CorrectionRequest"]["field"];

export const FIELDS: readonly Field[] = [
  "device", "software", "software_version", "operator", "acquisition_date", "cap", "posture",
  "attempts",
]; // prettier-ignore
export const UNKNOWN = "unknown";
export const TEXT_MAX = 200;
export const REASON_MAX = 500;

/** One field in the form: a value, or stated unknown. */
export type FieldInput = { unknown: boolean; value: string };

export type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ok"; value: T }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

const codePoints = (s: string) => Array.from(s).length;

/** The API value of a field, or null when the input is not acceptable yet. */
export function fieldValue(field: Field, input: FieldInput): string | number | null {
  if (input.unknown) return UNKNOWN;
  const text = input.value.trim();
  if (text === "") return null;
  if (field === "attempts") {
    return /^[1-9][0-9]*$/.test(text) ? Number(text) : null;
  }
  if (field === "acquisition_date") return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : null;
  return codePoints(text) <= TEXT_MAX ? text : null;
}

/** The form's inputs from a stored record (or empty ones for a new record). */
export function inputsFrom(values: MetadataValues | null): Record<Field, FieldInput> {
  const out = {} as Record<Field, FieldInput>;
  for (const f of FIELDS) {
    const v = values?.[f];
    out[f] =
      v === undefined
        ? { unknown: false, value: "" }
        : v === UNKNOWN
          ? { unknown: true, value: "" }
          : { unknown: false, value: String(v) };
  }
  return out;
}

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

export function fetchMetadata(client: JudeClient, scanId: string): Promise<Loaded<ScanMetadata>> {
  return call(() =>
    client.GET("/api/v1/scans/{scan_id}/metadata", { params: { path: { scan_id: scanId } } }),
  );
}

export function putMetadata(
  client: JudeClient,
  scanId: string,
  body: MetadataValues,
  idempotencyKey: string,
): Promise<Loaded<ScanMetadata>> {
  return call(() =>
    client.PUT("/api/v1/scans/{scan_id}/metadata", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": idempotencyKey } },
      body,
    }),
  );
}

export function postCorrection(
  client: JudeClient,
  scanId: string,
  body: components["schemas"]["CorrectionRequest"],
  idempotencyKey: string,
): Promise<Loaded<ScanMetadata>> {
  return call(() =>
    client.POST("/api/v1/scans/{scan_id}/metadata-corrections", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": idempotencyKey } },
      body,
    }),
  );
}

/** Exactly once per request body: the same body keeps its key (a retry), another gets a new one. */
export function keyKeeper(newKey: () => string): (body: unknown) => string {
  let last: { body: string; key: string } | null = null;
  return (body) => {
    const text = JSON.stringify(body);
    if (last === null || last.body !== text) last = { body: text, key: newKey() };
    return last.key;
  };
}
