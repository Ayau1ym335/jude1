// FN-CAS-02 list cases and show case contents, client side (TSK-CAS-02-U; FR-004, UR-05).
//
// GET /api/v1/cases?q=&include_archived=&limit= finds cases by the start of the case ID or the
// clinic reference (active first, then newest); GET /api/v1/cases/{id}/contents gives the case
// header (consent-reference status, real-data gate) and every object linked to the case, each
// with its type, version, creator and UTC time.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type CaseRow = components["schemas"]["CaseRow"];
export type CaseContents = components["schemas"]["CaseContents"];
export type CaseObject = components["schemas"]["CaseObject"];

export const QUERY_MAX = 64; // the server refuses longer searches

export type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ok"; value: T }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function listCases(
  client: JudeClient,
  q: string,
  includeArchived: boolean,
): Promise<Loaded<CaseRow[]>> {
  const query = q.trim();
  try {
    const { data, error } = await client.GET("/api/v1/cases", {
      params: {
        query: { ...(query === "" ? {} : { q: query }), include_archived: includeArchived },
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

export async function fetchContents(
  client: JudeClient,
  caseId: string,
): Promise<Loaded<CaseContents>> {
  try {
    const { data, error } = await client.GET("/api/v1/cases/{case_id}/contents", {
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
