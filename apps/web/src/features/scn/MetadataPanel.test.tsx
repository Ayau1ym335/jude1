// CT-FN-SCN-09: scan metadata. 'unknown' is stated explicitly (never an empty field); a locked
// record (after the first measurement) is shown with its corrections and changed only by a
// correction with a reason, linked to the original.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { MetadataPanel } from "./MetadataPanel";
import { FIELDS, fieldValue, inputsFrom, keyKeeper } from "./metadata";

const SCAN = "4d1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a33";
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
const RECORD = {
  device: "Синтетический сканер",
  software: "SynthScan",
  software_version: "2.1",
  operator: "unknown",
  acquisition_date: "2026-11-30",
  cap: "none",
  posture: "unknown",
  attempts: 2,
};

function meta(over: Record<string, unknown> = {}) {
  return {
    scan_id: SCAN,
    case_id: "J-0000005Q",
    recorded: false,
    locked: false,
    original: null,
    corrections: [],
    effective: null,
    recorded_by: null,
    recorded_at: null,
    ...over,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Sent = { method: string; path: string; body: unknown; key: string | null };

function setup(get: unknown, answers: Array<() => Response | Promise<Response>> = []) {
  const sent: Sent[] = [];
  let a = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      if (request.method === "GET") return json(get);
      sent.push({
        method: request.method,
        path,
        body: await request.clone().json(),
        key: request.headers.get("Idempotency-Key"),
      });
      return answers[Math.min(a++, answers.length - 1)]!();
    }),
  );
  render(<MetadataPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return { sent, user: userEvent.setup() };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("metadata values", () => {
  it("every field is a value or unknown, never empty", () => {
    expect(fieldValue("device", { unknown: true, value: "x" })).toBe("unknown");
    expect(fieldValue("device", { unknown: false, value: "  " })).toBeNull();
    expect(fieldValue("device", { unknown: false, value: " A " })).toBe("A");
    expect(fieldValue("device", { unknown: false, value: "x".repeat(201) })).toBeNull();
    expect(fieldValue("attempts", { unknown: false, value: "3" })).toBe(3);
    for (const bad of ["0", "1.5", "-1", "x"]) {
      expect(fieldValue("attempts", { unknown: false, value: bad })).toBeNull();
    }
    expect(fieldValue("acquisition_date", { unknown: false, value: "2026-11-30" })).toBe(
      "2026-11-30",
    );
    expect(fieldValue("acquisition_date", { unknown: false, value: "30.11.2026" })).toBeNull();
  });

  it("the form starts from the stored record", () => {
    const inputs = inputsFrom(RECORD as never);
    expect(inputs.operator).toEqual({ unknown: true, value: "" });
    expect(inputs.attempts).toEqual({ unknown: false, value: "2" });
    expect(Object.keys(inputsFrom(null))).toEqual([...FIELDS]);
  });

  it("a request body keeps its key on a retry and a changed body gets a new one", () => {
    let n = 0;
    const keyFor = keyKeeper(() => `k${++n}`);
    expect(keyFor({ a: 1 })).toBe("k1");
    expect(keyFor({ a: 1 })).toBe("k1");
    expect(keyFor({ a: 2 })).toBe("k2");
  });
});

describe("metadata panel", () => {
  it("records every field, 'unknown' explicitly", async () => {
    const { sent, user } = setup(meta(), [
      () =>
        json(
          meta({
            recorded: true,
            original: RECORD,
            effective: RECORD,
            recorded_at: "2026-12-10T08:00:00Z",
          }),
        ),
    ]);
    const submit = await screen.findByRole("button", { name: t("scn.meta.record") });
    expect((submit as HTMLButtonElement).disabled).toBe(true); // nothing filled yet
    const type = async (field: string, text: string) =>
      user.type(screen.getByLabelText(t(`scn.meta.${field}` as never)), text);
    const unknown = async (field: string) =>
      user.click(
        within(document.querySelector(`[data-field="${field}"]`) as HTMLElement).getByRole(
          "checkbox",
        ),
      );
    await type("device", RECORD.device);
    await type("software", RECORD.software);
    await type("software_version", RECORD.software_version);
    await unknown("operator");
    await type("acquisition_date", RECORD.acquisition_date);
    await type("cap", RECORD.cap);
    await unknown("posture");
    expect((submit as HTMLButtonElement).disabled).toBe(true); // attempts still empty
    await type("attempts", "2");
    await user.click(submit);
    expect(await screen.findByText(t("scn.meta.recorded"), { exact: false })).toBeTruthy();
    expect(sent).toEqual([
      {
        method: "PUT",
        path: `/api/v1/scans/${SCAN}/metadata`,
        body: RECORD,
        key: expect.any(String),
      },
    ]);
  });

  it("a locked record shows its corrections and takes a correction with a reason", async () => {
    const locked = meta({
      recorded: true,
      locked: true,
      original: RECORD,
      effective: { ...RECORD, attempts: 3 },
      corrections: [
        {
          seq: 1,
          field: "attempts",
          value_before: 2,
          value_after: 3,
          reason: "Пересчёт",
          corrected_by: "u",
          corrected_at: "2026-12-10T09:00:00Z",
        },
      ],
    });
    const { sent, user } = setup(locked, [() => json(locked)]);
    expect(await screen.findByText(t("scn.meta.locked"))).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("scn.meta.replace") })).toBeNull();
    const attempts = document.querySelector('[data-effective="attempts"]') as HTMLElement;
    expect(within(attempts).getByText("3")).toBeTruthy();
    const operator = document.querySelector('[data-effective="operator"]') as HTMLElement;
    expect(within(operator).getByText(t("scn.meta.unknown"))).toBeTruthy();
    expect(screen.getByText(/Пересчёт/)).toBeTruthy();
    const correct = screen.getByRole("button", {
      name: t("scn.meta.correct"),
    }) as HTMLButtonElement;
    await user.selectOptions(screen.getByLabelText(t("scn.meta.field")), "operator");
    await user.type(screen.getByLabelText(t("scn.meta.operator")), "Оператор 1");
    expect(correct.disabled).toBe(true); // no reason yet
    await user.type(screen.getByLabelText(t("scn.meta.reason")), " График смен ");
    await user.click(correct);
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      method: "POST",
      path: `/api/v1/scans/${SCAN}/metadata-corrections`,
      body: { field: "operator", value: "Оператор 1", reason: "График смен" },
      key: expect.any(String),
    });
  });

  it("shows the API's refusal (locked after the first measurement)", async () => {
    const refusal = {
      error: "METADATA_LOCKED",
      http_status: 409,
      message_ru: "Сведения закрыты для правки.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const recorded = meta({
      recorded: true,
      original: RECORD,
      effective: RECORD,
      recorded_at: "2026-12-10T08:00:00Z",
    });
    const { sent, user } = setup(recorded, [() => json(refusal, 409), () => json(refusal, 409)]);
    const replace = await screen.findByRole("button", { name: t("scn.meta.replace") });
    await user.click(replace);
    expect(await screen.findByText("Сведения закрыты для правки.")).toBeTruthy();
    await user.click(replace); // the same body again: the same key
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]!.key).toBe(sent[0]!.key);
  });
});
