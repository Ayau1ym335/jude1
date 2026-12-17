// CT-FN-CAS-03: archiving is never deletion. The case contents header offers archiving only for
// an active case and only after an explicit confirmation; an archived case stays visible,
// read-only, with no way to archive or delete it. The server's refusal (work still in use) is
// shown with its gates, and a retry of the same archiving keeps its Idempotency-Key.
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { CaseContentsPanel } from "./CaseContentsPanel";

const CASE = "J-0000005Q";
const AT = "2026-12-14T06:00:00Z";
const HEADER = {
  case_id: CASE,
  clinic_ref: "A-17/2026",
  status: "active",
  created_by: "00000000-0000-4000-8000-000000000001",
  created_by_name: "Админ клиники",
  created_at: "2026-12-10T08:00:00Z",
  archived_at: null,
  consent_references: 2,
  real_patient_data_enabled: "NOT_SET",
  config_version: 2,
};
const ARCHIVED = { ...HEADER, status: "archived", archived_at: AT };
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function setup(headers: object[], posts: Array<() => Response | Promise<Response>> = []) {
  const sent: Sent[] = [];
  let g = 0;
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      sent.push({ method: request.method, path, key: request.headers.get("Idempotency-Key") });
      if (request.method === "POST") {
        expect(path).toBe(`/api/v1/cases/${CASE}/archive`);
        return posts[Math.min(p++, posts.length - 1)]!();
      }
      expect(path).toBe(`/api/v1/cases/${CASE}/contents`);
      return json({ case: headers[Math.min(g++, headers.length - 1)], objects: [] });
    }),
  );
  render(<CaseContentsPanel client={createJudeClient("http://jude.test")} caseId={CASE} />);
  return { sent, user: userEvent.setup() };
}

const ask = () => screen.getByRole("button", { name: t("cas.archive.ask") });
const confirm = () => screen.getByRole("button", { name: t("cas.archive.confirm") });
type Sent = { method: string; path: string; key: string | null };
const posts = (sent: Sent[]) => sent.filter((s) => s.method === "POST");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("archive case", () => {
  it("archives only after the confirmation, then shows the case read-only", async () => {
    const { sent, user } = setup(
      [HEADER, ARCHIVED],
      [() => json({ case_id: CASE, status: "archived", archived_at: AT })],
    );
    await screen.findByText(t("cas.status.active"));
    await user.click(ask());
    expect(posts(sent)).toHaveLength(0); // asking is not archiving
    expect(screen.getByText(t("cas.archive.explain"))).toBeTruthy();
    await user.click(confirm());
    expect(await screen.findByText(t("cas.archive.readOnly"))).toBeTruthy();
    expect(posts(sent)).toHaveLength(1);
    expect(posts(sent)[0]!.key).toMatch(/.+/);
    expect(screen.getByText(t("cas.status.archived"))).toBeTruthy();
    expect(screen.getByText("2026-12-14 11:00 (UTC+05:00)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("cas.archive.ask") })).toBeNull();
    expect(sent.filter((s) => s.method === "GET")).toHaveLength(2); // reloaded from the server
  });

  it("cancelling sends nothing", async () => {
    const { sent, user } = setup([HEADER]);
    await screen.findByText(t("cas.status.active"));
    await user.click(ask());
    await user.click(screen.getByRole("button", { name: t("cas.archive.cancel") }));
    expect(screen.queryByText(t("cas.archive.explain"))).toBeNull();
    expect(posts(sent)).toHaveLength(0);
  });

  it("an archived case stays visible with nothing to archive or delete", async () => {
    setup([ARCHIVED]);
    expect(await screen.findByText(t("cas.archive.readOnly"))).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("offers no delete anywhere", async () => {
    setup([HEADER]);
    await screen.findByText(t("cas.status.active"));
    const buttons = screen.getAllByRole("button").map((b) => b.textContent ?? "");
    expect(buttons).toEqual([t("cas.archive.ask")]);
    expect(document.body.textContent).not.toMatch(/удал/i);
  });

  it("shows the refusal's gates and keeps the key on a retry", async () => {
    const inUse = {
      error: "ACTIVE_APPROVAL_IN_USE",
      http_status: 409,
      message_ru: "Есть незавершённая работа.",
      step: "CURRENT",
      gates: [
        {
          code: "ACTIVE_APPROVAL_IN_USE",
          detail: "job",
          message_ru: "Задание ещё выполняется",
          step: "CURRENT",
        },
      ],
      correlation_id: "c",
    };
    const { sent, user } = setup(
      [HEADER, ARCHIVED],
      [
        () => json(inUse, 409),
        () => Promise.reject(new TypeError("network")),
        () => json({ case_id: CASE, status: "archived", archived_at: AT }),
      ],
    );
    await screen.findByText(t("cas.status.active"));
    await user.click(ask());
    await user.click(confirm());
    expect(await screen.findByText("Задание ещё выполняется")).toBeTruthy();
    expect(screen.getByText(t("cas.status.active"))).toBeTruthy(); // not archived
    await user.click(confirm());
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText(t("cas.archive.unavailable"))).toBeTruthy();
    await user.click(confirm());
    expect(await screen.findByText(t("cas.archive.readOnly"))).toBeTruthy();
    const keys = posts(sent).map((s) => s.key);
    expect(keys).toHaveLength(3);
    expect(new Set(keys).size).toBe(1);
  });
});
