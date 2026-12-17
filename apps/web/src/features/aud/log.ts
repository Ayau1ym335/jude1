// FN-AUD-04 view and filter the audit log, client side (TSK-AUD-04-U; FR-122, NFR-08).
//
// GET /api/v1/audit (clinic admin) answers one page of events, newest first, and the total that
// match the filters. Filters are optional and combined with AND: case, user, event type and a
// UTC time range (inclusive). The CSV export (FN-AUD-05) takes exactly the same filter, so the
// total shown here is the CSV's row count. The server validates the filter (INVALID_FILTER).
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

export type AuditPage = components["schemas"]["AuditPage"];
export type AuditRow = components["schemas"]["AuditRow"];
export const PAGE_SIZE = 50; // the API's own default; at most 200

export type AuditFilter = {
  case_id?: string;
  user_id?: string;
  type?: string;
  at_from?: string;
  at_to?: string;
};

export type Answer<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

export async function fetchAuditPage(
  client: JudeClient,
  filter: AuditFilter,
  page: number,
): Promise<Answer<AuditPage>> {
  try {
    const { data, error } = await client.GET("/api/v1/audit", {
      params: { query: { ...filter, page, page_size: PAGE_SIZE } },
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

export type Account = components["schemas"]["User"];

/** The accounts, to filter by user and to name the actor of a row (the admin may list them). */
export async function fetchAccounts(client: JudeClient): Promise<Account[]> {
  try {
    const { data } = await client.GET("/api/v1/users");
    if (data) return data;
  } catch {
    // the view still works with the raw user IDs
  }
  return [];
}
