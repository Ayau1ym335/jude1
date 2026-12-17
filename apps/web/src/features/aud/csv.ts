// FN-AUD-05 export the audit log as CSV, client side (TSK-AUD-05-U; FR-122, INT-07, SEC-15).
//
// GET /api/v1/audit.csv takes exactly the view's filter (FN-AUD-04) and answers RFC 4180 CSV,
// UTF-8 with a byte-order mark (so spreadsheet software shows Cyrillic), one header line and one
// record per event. The server records the download (audit.exported) before it sends a byte;
// if it cannot, it refuses with AUDIT_UNAVAILABLE and no data leaves. The bytes are saved as
// received; they are only decoded here to count the records against the view's total.
import type { ErrorResponse, JudeClient } from "@jude/contracts";

import type { AuditFilter } from "./log";

export const FILE_NAME = "audit_log.csv"; // the server's Content-Disposition name

export type CsvAnswer =
  | { kind: "ok"; bytes: ArrayBuffer; events: number }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" }
  | { kind: "malformed" };

/** Records in RFC 4180 text (quoted fields may hold commas, quotes and line breaks). */
export function countRecords(text: string): number {
  let records = 0;
  let inQuotes = false;
  let pending = false; // characters seen since the last record ended
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQuotes) {
      // A quote ends the quoted part; an escaped quote ("") re-opens it at once, so it needs
      // no case of its own.
      if (c === '"') inQuotes = false;
      continue;
    }
    if (c === '"') {
      inQuotes = true;
      pending = true;
    } else if (c === "\n") {
      records++;
      pending = false;
    } else if (c !== "\r") {
      pending = true;
    }
  }
  if (inQuotes) throw new SyntaxError("unterminated quoted field");
  return records + (pending ? 1 : 0);
}

export async function fetchAuditCsv(client: JudeClient, filter: AuditFilter): Promise<CsvAnswer> {
  let bytes: ArrayBuffer;
  try {
    const { data, error } = await client.GET("/api/v1/audit.csv", {
      params: { query: { ...filter } },
      parseAs: "arrayBuffer",
    });
    if (error && typeof error === "object" && "error" in error) {
      return { kind: "refused", error: error as ErrorResponse };
    }
    if (!(data instanceof ArrayBuffer)) return { kind: "unavailable" };
    bytes = data;
  } catch {
    return { kind: "unavailable" };
  }
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes); // drops the BOM
    const records = countRecords(text);
    if (records < 1) return { kind: "malformed" }; // not even the header line
    return { kind: "ok", bytes, events: records - 1 };
  } catch {
    return { kind: "malformed" };
  }
}
