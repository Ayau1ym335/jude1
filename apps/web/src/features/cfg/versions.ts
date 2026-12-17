// FN-CFG-03 second-person approval of a controlled configuration change, client side
// (TSK-CFG-03-U; FR-141, DEC-020).
//
//   GET  /api/v1/config/versions               every version, newest first
//   GET  /api/v1/config/versions/{v}           one version with its diff {section: {from, to}}
//   POST /api/v1/config/versions/{v}/approve   {decision: approve | refuse, reason?}
// Only a pending_approval version (a controlled change while the active version asks for a
// second person) can be decided, by a user other than its publisher: the server refuses the
// publisher (403 SELF_APPROVAL_FORBIDDEN, audited), a decided version (409 NOT_PENDING), and an
// approval after another version became active (409 VERSION_CONFLICT: publish again). A refusal
// needs a reason. Approving makes the version active and flags older approvals (FR-141).
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

import type { Answer } from "./config";

export type VersionSummary = components["schemas"]["VersionSummary"];
export type VersionDetail = components["schemas"]["VersionDetail"];
export type Decided = components["schemas"]["Decided"];
export type Decision = "approve" | "refuse";
export const REASON_MAX = 500; // the server's limit, in characters

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function listVersions(client: JudeClient): Promise<Answer<VersionSummary[]>> {
  try {
    const { data, error } = await client.GET("/api/v1/config/versions");
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export async function getVersion(
  client: JudeClient,
  version: number,
): Promise<Answer<VersionDetail>> {
  try {
    const { data, error } = await client.GET("/api/v1/config/versions/{version}", {
      params: { path: { version } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}

export async function decideVersion(
  client: JudeClient,
  version: number,
  decision: Decision,
  reason: string,
  idempotencyKey: string,
): Promise<Answer<Decided>> {
  const note = reason.trim();
  try {
    const { data, error } = await client.POST("/api/v1/config/versions/{version}/approve", {
      body: note === "" ? { decision } : { decision, reason: note },
      params: { path: { version }, header: { "Idempotency-Key": idempotencyKey } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}
