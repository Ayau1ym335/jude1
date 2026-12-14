// CT-FN-SCN-03: the technician confirms that a scan belongs to its case. The panel shows what
// to check, sends one confirmation (the server answers a repeat with the first, one event), and
// shows the server's refusals.
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { CaseConfirmationPanel } from "./CaseConfirmationPanel";

const SCAN = "4d1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a33";
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};

function view(over: Record<string, unknown> = {}) {
  return {
    scan_id: SCAN,
    case_id: "J-0000005Q",
    clinic_ref: "A-17/2026",
    file_name: "head.stl",
    uploaded_at: "2026-12-10T08:00:00Z",
    status: "parsed",
    import_sha: "b".repeat(64),
    case_confirmed: false,
    case_confirmed_by: null,
    case_confirmed_at: null,
    ...over,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Post = { body: unknown; key: string | null };

function setup(get: unknown, posts: Array<() => Response | Promise<Response>> = []) {
  const sent: Post[] = [];
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/v1/display-settings") return json(SETTINGS);
      if (request.method === "POST") {
        expect(url.pathname).toBe(`/api/v1/scans/${SCAN}/confirm-case`);
        sent.push({
          body: await request.clone().json(),
          key: request.headers.get("Idempotency-Key"),
        });
        return posts[Math.min(p++, posts.length - 1)]!();
      }
      expect(url.pathname).toBe(`/api/v1/scans/${SCAN}/case-confirmation`);
      return json(get);
    }),
  );
  render(<CaseConfirmationPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return { sent, user: userEvent.setup() };
}

const button = () => screen.getByRole("button", { name: t("scn.confirm.submit") });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("case confirmation", () => {
  it("shows the case and the file to check, then records the confirmation", async () => {
    const done = view({
      case_confirmed: true,
      case_confirmed_by: "u",
      case_confirmed_at: "2026-12-10T09:15:00Z",
    });
    const { sent, user } = setup(view(), [() => json(done)]);
    expect(await screen.findByText("J-0000005Q")).toBeTruthy();
    expect(screen.getByText("A-17/2026")).toBeTruthy();
    expect(screen.getByText("head.stl")).toBeTruthy();
    expect(await screen.findByText("2026-12-10 13:00 (UTC+05:00)")).toBeTruthy();
    await user.click(button());
    const status = await screen.findByText(t("scn.confirm.confirmed"), { exact: false });
    expect(status.getAttribute("data-confirmed")).toBe("true");
    expect(await screen.findByText("2026-12-10 14:15 (UTC+05:00)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("scn.confirm.submit") })).toBeNull();
    expect(sent).toEqual([
      { body: { confirm: true }, key: expect.stringMatching(/^[0-9a-f-]{36}$/) },
    ]);
  });

  it("an already confirmed scan offers no second confirmation", async () => {
    setup(
      view({
        case_confirmed: true,
        case_confirmed_by: "u",
        case_confirmed_at: "2026-12-10T09:15:00Z",
      }),
    );
    expect(await screen.findByText(t("scn.confirm.confirmed"), { exact: false })).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("a scan that is not parsed yet cannot be confirmed", async () => {
    setup(view({ status: "uploaded", import_sha: null }));
    const note = await screen.findByText(t("scn.confirm.notParsed"));
    expect(note.getAttribute("data-confirmed")).toBe("false");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("retries with the same key after an unreachable server", async () => {
    const { sent, user } = setup(view(), [
      () => Promise.reject(new TypeError("offline")),
      () =>
        json(
          view({
            case_confirmed: true,
            case_confirmed_by: "u",
            case_confirmed_at: "2026-12-10T09:15:00Z",
          }),
        ),
    ]);
    await screen.findByText("head.stl");
    await user.click(button());
    expect(await screen.findByText(t("scn.confirm.unavailableSubmit"))).toBeTruthy();
    await user.click(button());
    await screen.findByText(t("scn.confirm.confirmed"), { exact: false });
    expect(sent).toHaveLength(2);
    expect(sent[1]!.key).toBe(sent[0]!.key);
  });

  it("shows the API's refusal", async () => {
    const refusal = {
      error: "CASE_ARCHIVED",
      http_status: 409,
      message_ru: "Случай в архиве.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { user } = setup(view(), [() => json(refusal, 409)]);
    await screen.findByText("head.stl");
    await user.click(button());
    expect(await screen.findByText("Случай в архиве.")).toBeTruthy();
    expect(button()).toBeTruthy(); // still unconfirmed
  });
});
