// CT-FN-AUD-05: the CSV download exports exactly the view's filter, is saved byte for byte (BOM
// and Cyrillic kept), and its event count is stated against the view's total. Refusals
// (AUDIT_UNAVAILABLE, INVALID_FILTER) are the server's and nothing is saved then.
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { AuditLog } from "./AuditLog";
import { saveFile } from "./save";

vi.mock("./save", () => ({ saveFile: vi.fn() }));

const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
const HEADER = "seq,at_utc,type,user_id,role,object_type,object_id,object_version,summary,hash";

function csv(rows: number): Uint8Array<ArrayBuffer> {
  const lines = [HEADER];
  for (let i = rows; i >= 1; i--) {
    lines.push(
      `${i},2026-12-14T06:30:00.000000Z,case.created,,clinic_admin,case,J-0000005Q,1,` +
        `"{""after"":{""clinic_ref"":""А-17/2026""},""before"":null}",${"ab".repeat(32)}`,
    );
  }
  const text = `﻿${lines.join("\r\n")}\r\n`;
  return new TextEncoder().encode(text);
}

function event(seq: number) {
  return {
    seq,
    at_utc: "2026-12-14T06:30:00Z",
    type: "case.created",
    user_id: null,
    role: "clinic_admin",
    object_type: "case",
    object_id: "J-0000005Q",
    object_version: 1,
    case_id: "J-0000005Q",
    ui_session_id: null,
    summary_before: null,
    summary_after: null,
    hash: "ab".repeat(32),
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, status: number, message: string) {
  return json(
    {
      error: code,
      http_status: status,
      message_ru: message,
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    },
    status,
  );
}

type Reply = () => Response | Promise<Response>;

function setup(total: number, csvReplies: Reply[]) {
  const views: URLSearchParams[] = [];
  const exports: URLSearchParams[] = [];
  let n = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/v1/display-settings") return json(SETTINGS);
      if (url.pathname === "/api/v1/users") return json([]);
      if (url.pathname === "/api/v1/audit") {
        views.push(url.searchParams);
        const items = Array.from({ length: Math.min(total, 50) }, (_, i) => event(total - i));
        return json({ items, total, page: 1, page_size: 50 });
      }
      expect(url.pathname).toBe("/api/v1/audit.csv");
      exports.push(url.searchParams);
      return csvReplies[Math.min(n++, csvReplies.length - 1)]!();
    }),
  );
  render(<AuditLog client={createJudeClient("http://jude.test")} />);
  return { views, exports, user: userEvent.setup() };
}

const fileReply = (bytes: Uint8Array<ArrayBuffer>) => () =>
  new Response(bytes, {
    headers: {
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": 'attachment; filename="audit_log.csv"',
    },
  });
const button = () => screen.getByRole("button", { name: t("aud.csv.download") });

beforeEach(() => vi.mocked(saveFile).mockClear());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("audit log CSV", () => {
  it("exports exactly the view's filter and saves the bytes as received", async () => {
    const bytes = csv(3);
    const { views, exports, user } = setup(3, [fileReply(bytes)]);
    await screen.findByText(`${t("aud.log.total")} 3`);
    await user.type(screen.getByLabelText(t("aud.log.case")), "J-0000005Q");
    await user.type(screen.getByLabelText(t("aud.log.from")), "2026-12-01");
    await user.click(screen.getByRole("button", { name: t("aud.log.apply") }));
    await vi.waitFor(() => expect(views).toHaveLength(2));
    await user.click(await screen.findByRole("button", { name: t("aud.csv.download") }));
    expect(await screen.findByText(`${t("aud.csv.saved")} 3`)).toBeTruthy();
    const view = Object.fromEntries(views[1]!.entries());
    delete view.page;
    delete view.page_size;
    expect(Object.fromEntries(exports[0]!.entries())).toEqual(view);
    expect(view).toEqual({ case_id: "J-0000005Q", at_from: "2026-11-30T19:00:00.000000Z" });
    expect(saveFile).toHaveBeenCalledTimes(1);
    const [saved, name, type] = vi.mocked(saveFile).mock.calls[0]!;
    expect(name).toBe("audit_log.csv");
    expect(type).toBe("text/csv");
    expect(Array.from(new Uint8Array(saved))).toEqual(Array.from(bytes)); // BOM kept, as sent
    const text = new TextDecoder().decode(saved);
    expect(text).toContain("А-17/2026"); // Cyrillic preserved
    expect(screen.queryByText(t("aud.csv.changed"), { exact: false })).toBeNull();
  });

  it("says when the file's count differs from the view's total", async () => {
    const { user } = setup(2, [fileReply(csv(3))]);
    await screen.findByText(`${t("aud.log.total")} 2`);
    await user.click(button());
    expect(await screen.findByText(t("aud.csv.changed"), { exact: false })).toBeTruthy();
    expect(saveFile).toHaveBeenCalledTimes(1);
  });

  it("shows the server's refusal and saves nothing", async () => {
    const { user } = setup(1, [
      () => refusal("AUDIT_UNAVAILABLE", 503, "Журнал аудита недоступен."),
    ]);
    await screen.findByText(`${t("aud.log.total")} 1`);
    await user.click(button());
    expect(await screen.findByText("Журнал аудита недоступен.")).toBeTruthy();
    expect(saveFile).not.toHaveBeenCalled();
  });

  it("saves nothing from an unreachable server or a file that is not CSV", async () => {
    const { user } = setup(1, [
      () => Promise.reject(new TypeError("network")),
      fileReply(new TextEncoder().encode('h\r\n"open')),
      fileReply(new Uint8Array([0xff, 0xfe, 0x00])),
      fileReply(new Uint8Array([])),
    ]);
    await screen.findByText(`${t("aud.log.total")} 1`);
    await user.click(button());
    expect(await screen.findByText(t("aud.csv.unavailable"))).toBeTruthy();
    for (let i = 0; i < 3; i++) {
      await user.click(button());
      expect(await screen.findByText(t("aud.csv.malformed"))).toBeTruthy();
    }
    expect(saveFile).not.toHaveBeenCalled();
  });

  it("an export result does not outlive its filter", async () => {
    const { views, user } = setup(1, [fileReply(csv(1))]);
    await screen.findByText(`${t("aud.log.total")} 1`);
    await user.click(button());
    expect(await screen.findByText(`${t("aud.csv.saved")} 1`)).toBeTruthy();
    await user.type(screen.getByLabelText(t("aud.log.type")), "case.created");
    await user.click(screen.getByRole("button", { name: t("aud.log.apply") }));
    await vi.waitFor(() => expect(views).toHaveLength(2));
    await vi.waitFor(() => expect(screen.queryByText(`${t("aud.csv.saved")} 1`)).toBeNull());
  });
});
