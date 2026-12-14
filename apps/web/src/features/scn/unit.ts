// FN-SCN-04 confirm length unit, client side (TSK-SCN-04-U; FR-012, SAF-04; IDR-24).
//
// STL, OBJ and PLY carry no unit. GET /api/v1/scans/{id}/unit gives the scan's bounding-box
// extents under each of mm, cm, m and inch side by side; no unit is proposed or preselected
// (IDR-24). The technician states the unit with POST .../confirm-unit {unit}; the worker then
// makes the scan in mm (exact scaling) and, until it exists, geometry steps refuse the scan with
// UNIT_NOT_CONFIRMED.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type ScanUnit = components["schemas"]["ScanUnit"];
export type Unit = NonNullable<ScanUnit["unit"]>;
export const UNITS: readonly Unit[] = ["mm", "cm", "m", "inch"];

export type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ok"; value: T }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function fetchUnit(client: JudeClient, scanId: string): Promise<Loaded<ScanUnit>> {
  try {
    const { data, error } = await client.GET("/api/v1/scans/{scan_id}/unit", {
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

export async function confirmUnit(
  client: JudeClient,
  scanId: string,
  unit: Unit,
  idempotencyKey: string,
): Promise<Loaded<ScanUnit>> {
  try {
    const { data, error } = await client.POST("/api/v1/scans/{scan_id}/confirm-unit", {
      params: { path: { scan_id: scanId }, header: { "Idempotency-Key": idempotencyKey } },
      body: { unit },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}
