// FN-CFG-01 edit the configuration draft, client side (TSK-CFG-01-U; FR-140, DATA-02, DATA-07,
// FR-054, DATA-22, NFR-09; IDR-23).
//
//   GET  /api/v1/config/schema                  config/1 (JSON Schema, no defaults anywhere)
//   GET  /api/v1/config/draft                   the open draft (404 NOT_FOUND: none is open)
//   POST /api/v1/config/draft {test_only}       open one: a copy of the active version, or with
//                                               no active version every section NOT_SET
//   PUT  /api/v1/config/draft/sections/{name}   {value} — a value of the section's type or
//                                               "NOT_SET"; If-Match: the draft's revision
//                                               (409 VERSION_CONFLICT when someone saved first)
// Writes carry an Idempotency-Key. The server validates the whole resulting document (422
// CONFIG_SCHEMA, one gate per JSON pointer) and refuses test-only drafts in production (422
// TEST_ONLY_VALUE). Edits are not audited one by one; publication is (FN-CFG-02).
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

import type { Schema } from "./schemaForm";

export type Draft = components["schemas"]["Draft"];

export type Answer<T> =
  { kind: "ok"; value: T } | { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" };

function refusal(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

/** The config/1 document schema: {properties: {sections: {properties: {name: schema}}}}. */
export type DocumentSchema = { properties: { sections: { properties: Record<string, Schema> } } };

export async function fetchSchema(client: JudeClient): Promise<Answer<DocumentSchema>> {
  try {
    const { data, error } = await client.GET("/api/v1/config/schema");
    if (data) return { kind: "ok", value: data as unknown as DocumentSchema };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

/** The open draft, or null when none is open. */
export async function fetchDraft(client: JudeClient): Promise<Answer<Draft | null>> {
  try {
    const { data, error } = await client.GET("/api/v1/config/draft");
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused?.error === "NOT_FOUND") return { kind: "ok", value: null };
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}

export async function createDraft(
  client: JudeClient,
  testOnly: boolean,
  idempotencyKey: string,
): Promise<Answer<Draft>> {
  try {
    const { data, error } = await client.POST("/api/v1/config/draft", {
      body: { test_only: testOnly },
      params: { header: { "Idempotency-Key": idempotencyKey } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}

export async function saveSection(
  client: JudeClient,
  section: string,
  value: unknown,
  revision: number,
  idempotencyKey: string,
): Promise<Answer<Draft>> {
  try {
    const { data, error } = await client.PUT("/api/v1/config/draft/sections/{section}", {
      body: { value },
      params: {
        path: { section },
        header: { "Idempotency-Key": idempotencyKey, "If-Match": `"${revision}"` },
      },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // as above
  }
  return { kind: "unavailable" };
}

// --- FN-CFG-02 publish (TSK-CFG-02-U) --------------------------------------------------------
//
//   POST /api/v1/config/draft/publish {comment?}   If-Match: the draft's revision
// turns the draft into version n+1 with its diff and diff_sha (SHA-256 of the RFC 8785 JSON of
// the diff, ALG-55), audited as config.published. A controlled change (FR-141) flags the
// approvals of older versions without a released export for re-approval; when the active
// version asks for a second person (DEC-020) it waits as pending_approval and the active
// version stays in force. Refusals: CONFIG_SCHEMA, TEST_ONLY_VALUE, PRIVACY_RECORD_REQUIRED,
// VERSION_CONFLICT (the draft changed, or another version was published since it was opened).

export type Published = components["schemas"]["Published"];
export const COMMENT_MAX = 500; // the server's limit, in characters

export async function publishDraft(
  client: JudeClient,
  comment: string,
  revision: number,
  idempotencyKey: string,
): Promise<Answer<Published>> {
  const note = comment.trim();
  try {
    const { data, error } = await client.POST("/api/v1/config/draft/publish", {
      body: note === "" ? {} : { comment: note },
      params: { header: { "Idempotency-Key": idempotencyKey, "If-Match": `"${revision}"` } },
    });
    if (data) return { kind: "ok", value: data };
    const refused = refusal(error);
    if (refused) return { kind: "refused", error: refused };
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}
