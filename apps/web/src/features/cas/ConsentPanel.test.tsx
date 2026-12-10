// CT-FN-CAS-04: the case's consent reference. Scope values are exactly the enumerated four;
// whether upload is possible comes from the server (upload without a reference that covers
// care is refused there with CONSENT_REF_MISSING); every change is a new version.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { ConsentPanel } from "./ConsentPanel";

const CASE = "J-0000005Q";

function version(n: number, scopes: string[]) {
  return {
    version: n,
    document_id: `SOGL-${n}`,
    document_date: "2026-11-30",
    scopes,
    upload_eligible: scopes.includes("care"),
    created_by: "00000000-0000-4000-8000-000000000001",
    created_at: "2026-12-10T08:00:00Z",
  };
}

function history(...versions: ReturnType<typeof version>[]) {
  const newest = [...versions].reverse();
  return { case_id: CASE, current: newest[0] ?? null, versions: newest };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Put = { body: { document_id: string; date: string; scopes: string[] }; key: string | null };

function setup(gets: Array<() => Response>, puts: Array<() => Response | Promise<Response>> = []) {
  const sent: Put[] = [];
  let g = 0;
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      if (request.method === "PUT") {
        sent.push({
          body: await request.clone().json(),
          key: request.headers.get("Idempotency-Key"),
        });
        return puts[Math.min(p++, puts.length - 1)]!();
      }
      expect(new URL(request.url).pathname).toBe(`/api/v1/cases/${CASE}/consent-ref`);
      return gets[Math.min(g++, gets.length - 1)]!();
    }),
  );
  render(<ConsentPanel client={createJudeClient("http://jude.test")} caseId={CASE} />);
  return { sent, user: userEvent.setup() };
}

async function fill(user: ReturnType<typeof userEvent.setup>, doc: string, scopes: string[]) {
  await user.type(screen.getByLabelText(t("cas.consent.documentId")), doc);
  await user.type(screen.getByLabelText(t("cas.consent.date")), "2026-11-30");
  for (const s of scopes)
    await user.click(screen.getByLabelText(t(`cas.consent.scope.${s}` as never)));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("consent reference", () => {
  it("offers exactly the enumerated scopes and sends them in that order", async () => {
    const { sent, user } = setup(
      [() => json(history()), () => json(history(version(1, ["care", "external_sharing"])))],
      [() => json(version(1, ["care", "external_sharing"]))],
    );
    await screen.findByText(t("cas.consent.none"));
    const boxes = screen.getAllByRole("checkbox") as HTMLInputElement[];
    expect(boxes.map((b) => b.value)).toEqual([
      "care",
      "internal_qa",
      "model_development",
      "external_sharing",
    ]);
    await fill(user, " SOGL-1 ", ["external_sharing", "care"]);
    await user.click(screen.getByRole("button", { name: t("cas.consent.submit") }));
    expect(await screen.findByText(t("cas.consent.eligible"))).toBeTruthy();
    expect(sent).toHaveLength(1);
    expect(sent[0]!.body).toEqual({
      document_id: "SOGL-1",
      date: "2026-11-30",
      scopes: ["care", "external_sharing"],
    });
    expect(sent[0]!.key).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("shows whether upload is possible from the server's answer", async () => {
    setup([() => json(history(version(1, ["care"]), version(2, ["internal_qa"])))]);
    const status = await screen.findByText(t("cas.consent.notEligible"));
    expect(status.getAttribute("data-eligible")).toBe("false");
    expect(screen.getByText(t("cas.consent.history"))).toBeTruthy(); // version 1 kept
    const details = screen.getByText(t("cas.consent.history")).closest("details")!;
    expect(within(details).getByText("SOGL-1")).toBeTruthy();
  });

  it("without a reference, upload is shown as unavailable", async () => {
    setup([() => json(history())]);
    const none = await screen.findByText(t("cas.consent.none"));
    expect(none.getAttribute("data-eligible")).toBe("false");
    expect(screen.getByRole("button", { name: t("cas.consent.submit") })).toBeTruthy();
  });

  it("needs a document ID of at most 64 characters, a date and at least one scope", async () => {
    const { sent, user } = setup([() => json(history())]);
    await screen.findByText(t("cas.consent.none"));
    const button = () =>
      screen.getByRole("button", { name: t("cas.consent.submit") }) as HTMLButtonElement;
    expect(button().disabled).toBe(true);
    await fill(user, "x".repeat(65), ["care"]);
    expect(screen.getByText(t("cas.consent.documentIdTooLong"))).toBeTruthy();
    expect(button().disabled).toBe(true);
    await user.type(screen.getByLabelText(t("cas.consent.documentId")), "{Backspace}");
    expect(button().disabled).toBe(false);
    await user.click(screen.getByLabelText(t("cas.consent.scope.care")));
    expect(button().disabled).toBe(true); // no scope left
    expect(sent).toHaveLength(0);
  });

  it("shows the API's refusal (archived case)", async () => {
    const refusal = {
      error: "CASE_ARCHIVED",
      http_status: 409,
      message_ru: "Случай в архиве.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { user } = setup([() => json(history())], [() => json(refusal, 409)]);
    await screen.findByText(t("cas.consent.none"));
    await fill(user, "SOGL-1", ["care"]);
    await user.click(screen.getByRole("button", { name: t("cas.consent.submit") }));
    expect(await screen.findByText("Случай в архиве.")).toBeTruthy();
  });

  it("records a version once: the retry after an unreachable server reuses the key", async () => {
    const { sent, user } = setup(
      [() => json(history()), () => json(history(version(1, ["care"])))],
      [() => Promise.reject(new TypeError("offline")), () => json(version(1, ["care"]))],
    );
    await screen.findByText(t("cas.consent.none"));
    await fill(user, "SOGL-1", ["care"]);
    await user.click(screen.getByRole("button", { name: t("cas.consent.submit") }));
    expect(await screen.findByText(t("cas.consent.unavailableSubmit"))).toBeTruthy();
    await user.click(screen.getByRole("button", { name: t("cas.consent.submit") }));
    await screen.findByText(t("cas.consent.eligible"));
    expect(sent).toHaveLength(2);
    expect(sent[1]!.key).toBe(sent[0]!.key);
  });
});

describe("consent reference versions", () => {
  it("each recorded version is its own request", async () => {
    const { sent, user } = setup(
      [
        () => json(history()),
        () => json(history(version(1, ["care"]))),
        () => json(history(version(1, ["care"]), version(2, ["care", "internal_qa"]))),
      ],
      [() => json(version(1, ["care"])), () => json(version(2, ["care", "internal_qa"]))],
    );
    await screen.findByText(t("cas.consent.none"));
    await fill(user, "SOGL-1", ["care"]);
    await user.click(screen.getByRole("button", { name: t("cas.consent.submit") }));
    await screen.findByText(t("cas.consent.recordNew"));
    await fill(user, "SOGL-2", ["care", "internal_qa"]);
    await user.click(screen.getByRole("button", { name: t("cas.consent.submit") }));
    await screen.findByText("SOGL-2");
    expect(sent).toHaveLength(2);
    expect(sent[1]!.key).not.toBe(sent[0]!.key);
  });
});
