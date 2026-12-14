// CT-FN-CAS-05: secondary use of a scan. A new scan is not_permitted; a change names the case's
// current consent reference (above not_permitted) and is logged by the server; a technician's
// change is refused there (403), and the refusal is shown.
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { SecondaryUsePanel } from "./SecondaryUsePanel";

const SCAN = "4d1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a33";
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};

function use(level = "not_permitted", history: unknown[] = []) {
  return { scan_id: SCAN, case_id: "J-0000005Q", level, consent_version: null, history };
}

function consent(version: number | null) {
  const current =
    version === null
      ? null
      : {
          version,
          document_id: "SOGL-1",
          document_date: "2026-11-30",
          scopes: ["care", "internal_qa", "model_development"],
          upload_eligible: true,
          created_by: "u",
          created_at: "2026-12-10T08:00:00Z",
        };
  return { case_id: "J-0000005Q", current, versions: current === null ? [] : [current] };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Put = { body: unknown; key: string | null };

function setup(
  get: unknown,
  consentVersion: number | null,
  puts: Array<() => Response | Promise<Response>> = [],
) {
  const sent: Put[] = [];
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      if (path === "/api/v1/cases/J-0000005Q/consent-ref") return json(consent(consentVersion));
      if (request.method === "PUT") {
        sent.push({
          body: await request.clone().json(),
          key: request.headers.get("Idempotency-Key"),
        });
        return puts[Math.min(p++, puts.length - 1)]!();
      }
      expect(path).toBe(`/api/v1/scans/${SCAN}/secondary-use`);
      return json(get);
    }),
  );
  render(<SecondaryUsePanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return { sent, user: userEvent.setup() };
}

const button = () => screen.getByRole("button", { name: t("cas.use.submit") }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("secondary use", () => {
  it("a new scan is not permitted, and nothing is chosen in advance", async () => {
    setup(use(), 3);
    const status = await screen.findByText(`${t("cas.use.current")} ${t("cas.use.not_permitted")}`);
    expect(status.getAttribute("data-level")).toBe("not_permitted");
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).every((r) => !r.checked)).toBe(
      true,
    );
    expect(button().disabled).toBe(true);
  });

  it("a level above not_permitted names the current consent reference", async () => {
    const changed = use("model_development", [
      {
        seq: 1,
        level: "model_development",
        consent_version: 3,
        changed_by: "a",
        changed_at: "2026-12-10T09:00:00Z",
      },
    ]);
    const { sent, user } = setup(use(), 3, [() => json(changed)]);
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("cas.use.model_development")));
    expect(await screen.findByText(`${t("cas.use.relies")} 3`)).toBeTruthy();
    await user.click(button());
    expect(
      await screen.findByText(`${t("cas.use.current")} ${t("cas.use.model_development")}`),
    ).toBeTruthy();
    expect(await screen.findByText(/2026-12-10 14:00/)).toBeTruthy();
    expect(sent).toEqual([
      { body: { level: "model_development", consent_version: 3 }, key: expect.any(String) },
    ]);
  });

  it("lowering to not_permitted needs no consent reference", async () => {
    const { sent, user } = setup(use("internal_qa"), null, [() => json(use())]);
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("cas.use.not_permitted")));
    expect(screen.queryByText(t("cas.use.noConsent"))).toBeNull();
    await user.click(button());
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.body).toEqual({ level: "not_permitted" });
  });

  it("says when no consent reference exists for a higher level", async () => {
    setup(use(), null);
    await screen.findAllByRole("radio");
    await userEvent.setup().click(screen.getByLabelText(t("cas.use.internal_qa")));
    const note = await screen.findByText(t("cas.use.noConsent"));
    expect(note.getAttribute("data-consent")).toBe("none");
  });

  it("shows the API's refusal (scope not covered, technician refused)", async () => {
    const scope = {
      error: "SCOPE_NOT_COVERED",
      http_status: 422,
      message_ru: "Согласие не охватывает это использование.",
      step: "CURRENT",
      gates: [
        {
          code: "SCOPE_NOT_COVERED",
          detail: "external_sharing",
          message_ru: "Не охвачено: передача внешним сторонам",
          step: "CURRENT",
        },
      ],
      correlation_id: "c",
    };
    const role = {
      error: "ROLE_FORBIDDEN",
      http_status: 403,
      message_ru: "Действие недоступно для вашей роли.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { sent, user } = setup(use(), 3, [() => json(scope, 422), () => json(role, 403)]);
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("cas.use.external_sharing")));
    await user.click(button());
    expect(await screen.findByText("Не охвачено: передача внешним сторонам")).toBeTruthy();
    await user.click(screen.getByLabelText(t("cas.use.internal_qa")));
    await user.click(button());
    expect(await screen.findByText("Действие недоступно для вашей роли.")).toBeTruthy();
    expect(sent[1]!.key).not.toBe(sent[0]!.key); // another level, another change
  });
});

describe("secondary use, lowering", () => {
  it("withdrawing names no consent reference even when one exists", async () => {
    const { sent, user } = setup(use("model_development"), 3, [() => json(use())]);
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("cas.use.not_permitted")));
    await user.click(button());
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]!.body).toEqual({ level: "not_permitted" });
  });
});
