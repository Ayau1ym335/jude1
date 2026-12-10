// CT-FN-CAS-01: the clinic admin opens a pseudonymous case. The form asks for nothing but an
// optional clinic reference (DATA-10) and submits exactly once per case (FN-API-01).
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { CreateCaseForm } from "./CreateCaseForm";

const CREATED = {
  case_id: "J-0000005Q",
  clinic_ref: "A-17/2026",
  status: "active",
  created_at: "2026-12-10T08:00:00Z",
  warnings: [],
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Sent = { body: unknown; key: string | null };

function setup(answers: Array<() => Response | Promise<Response>>) {
  const sent: Sent[] = [];
  let i = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      sent.push({
        body: await request.clone().json(),
        key: request.headers.get("Idempotency-Key"),
      });
      return answers[Math.min(i++, answers.length - 1)]!();
    }),
  );
  const onCreated = vi.fn();
  render(<CreateCaseForm client={createJudeClient("http://jude.test")} onCreated={onCreated} />);
  return { sent, onCreated, user: userEvent.setup() };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("create case", () => {
  it("opens a case and shows its server-generated ID", async () => {
    const { sent, onCreated, user } = setup([() => json(CREATED, 201)]);
    await user.type(screen.getByLabelText(t("cas.create.clinicRef")), "  A-17/2026 ");
    await user.click(screen.getByRole("button", { name: t("cas.create.submit") }));
    expect(await screen.findByText("J-0000005Q")).toBeTruthy();
    expect(sent).toHaveLength(1);
    expect(sent[0]!.body).toEqual({ clinic_ref: "A-17/2026" });
    expect(sent[0]!.key).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(onCreated).toHaveBeenCalledWith(CREATED);
    expect(screen.getByRole("link", { name: t("cas.create.open") }).getAttribute("href")).toBe(
      "/cases/J-0000005Q/case",
    );
  });

  it("asks for no identity field: one optional input only (DATA-10)", () => {
    setup([() => json(CREATED, 201)]);
    const inputs = document.querySelectorAll("input, select, textarea");
    expect(inputs).toHaveLength(1);
    expect(inputs[0]!.getAttribute("name")).toBe("clinic_ref");
  });

  it("sends no clinic reference when the field is empty", async () => {
    const { sent, user } = setup([() => json({ ...CREATED, clinic_ref: null }, 201)]);
    await user.click(screen.getByRole("button", { name: t("cas.create.submit") }));
    await screen.findByText("J-0000005Q");
    expect(sent[0]!.body).toEqual({});
  });

  it("shows the duplicate warning and still creates the case", async () => {
    const warning = { code: "DUPLICATE_CLINIC_REF", message_ru: "Такая ссылка клиники уже есть." };
    const { user } = setup([() => json({ ...CREATED, warnings: [warning] }, 201)]);
    await user.click(screen.getByRole("button", { name: t("cas.create.submit") }));
    expect(await screen.findByText(warning.message_ru)).toBeTruthy();
    expect(screen.getByText("J-0000005Q")).toBeTruthy();
  });

  it("blocks a clinic reference over 64 characters, counted as the server counts them", async () => {
    const { sent, user } = setup([() => json(CREATED, 201)]);
    const field = screen.getByLabelText(t("cas.create.clinicRef"));
    await user.type(field, "😀".repeat(64));
    expect(screen.queryByText(t("cas.create.clinicRefTooLong"))).toBeNull(); // 64 code points
    await user.type(field, "x");
    expect(screen.getByText(t("cas.create.clinicRefTooLong"))).toBeTruthy();
    const button = screen.getByRole("button", { name: t("cas.create.submit") });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(sent).toHaveLength(0);
  });

  it("shows the API's refusal", async () => {
    const refusal = {
      error: "FIELD_TOO_LONG",
      http_status: 422,
      message_ru: "Поле слишком длинное.",
      step: "CURRENT",
      gates: [
        {
          code: "FIELD_TOO_LONG",
          detail: "/clinic_ref",
          message_ru: "Ссылка клиники: не более 64 символов.",
          step: "CURRENT",
        },
      ],
      correlation_id: "c",
    };
    const { user } = setup([() => json(refusal, 422)]);
    await user.click(screen.getByRole("button", { name: t("cas.create.submit") }));
    expect(await screen.findByText("Ссылка клиники: не более 64 символов.")).toBeTruthy();
  });

  it("retries with the same key after an unreachable server, then uses a new one", async () => {
    const { sent, user } = setup([
      () => Promise.reject(new TypeError("offline")),
      () => json(CREATED, 201),
      () => json({ ...CREATED, case_id: "J-0000005R" }, 201),
    ]);
    const submit = () => user.click(screen.getByRole("button", { name: t("cas.create.submit") }));
    await submit();
    expect(await screen.findByText(t("cas.create.unavailable"))).toBeTruthy();
    await submit();
    await screen.findByText("J-0000005Q");
    await submit();
    await screen.findByText("J-0000005R");
    expect(sent).toHaveLength(3);
    expect(sent[1]!.key).toBe(sent[0]!.key); // the same case, sent again
    expect(sent[2]!.key).not.toBe(sent[1]!.key); // a new case
  });
});
