// CT-FN-IAM-05: named individual accounts with exactly one role; role change, deactivation
// (confirmed first) and reactivation; no delete path; the server's refusals (LAST_ADMIN,
// LOGIN_TAKEN) are shown; every write carries an Idempotency-Key kept across retries of the
// same change; the password never stays on screen.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { UserAccounts } from "./UserAccounts";

const ADMIN = {
  id: "00000000-0000-4000-8000-000000000001",
  display_name: "Админ клиники",
  login: "admin",
  role: "clinic_admin",
  active: true,
  created_at: "2026-12-10T08:00:00Z",
};
const TECH = {
  id: "00000000-0000-4000-8000-000000000002",
  display_name: "Техник Один",
  login: "tech1",
  role: "technician",
  active: true,
  created_at: "2026-12-11T08:00:00Z",
};
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
const PASSWORD = "correct-horse-1";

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

type Sent = { method: string; path: string; key: string | null; body: unknown };
type Reply = () => Response | Promise<Response>;

function setup(lists: object[][], writes: Reply[] = []) {
  const sent: Sent[] = [];
  let g = 0;
  let w = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      const body = request.method === "GET" ? null : await request.clone().json();
      sent.push({
        method: request.method,
        path,
        key: request.headers.get("Idempotency-Key"),
        body,
      });
      if (request.method === "GET") {
        expect(path).toBe("/api/v1/users");
        return json(lists[Math.min(g++, lists.length - 1)]);
      }
      return writes[Math.min(w++, writes.length - 1)]!();
    }),
  );
  render(<UserAccounts client={createJudeClient("http://jude.test")} />);
  return { sent, user: userEvent.setup() };
}

const writes = (sent: Sent[]) => sent.filter((s) => s.method !== "GET");
const gets = (sent: Sent[]) => sent.filter((s) => s.method === "GET");
const row = (login: string) => screen.getByText(login).closest("tr")!;
const createButton = () => screen.getByRole("button", { name: t("iam.users.create") });

async function fillForm(user: ReturnType<typeof userEvent.setup>, role = "technician") {
  await user.type(screen.getByLabelText(t("iam.users.name")), " Техник Два ");
  await user.type(screen.getByLabelText(t("iam.users.login")), "tech2");
  await user.selectOptions(screen.getByLabelText(t("iam.users.role")), role);
  await user.type(screen.getByLabelText(t("iam.users.password")), PASSWORD);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("user accounts", () => {
  it("lists the accounts with role, state and creation time, and no delete", async () => {
    setup([[ADMIN, { ...TECH, active: false }]]);
    await screen.findByText("tech1");
    expect(screen.getAllByRole("row")).toHaveLength(3); // header + two accounts
    const tech = row("tech1");
    expect(within(tech).getByText(t("iam.users.inactive"))).toBeTruthy();
    expect(within(row("admin")).getByText(t("iam.users.active"))).toBeTruthy();
    expect(await within(tech).findByText("2026-12-11 13:00 (UTC+05:00)")).toBeTruthy();
    expect(within(tech).getByRole("button", { name: t("iam.users.reactivate") })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /удал/i })).toBeNull();
    expect(document.body.textContent).not.toMatch(/удал/i);
  });

  it("creates a named account with exactly the chosen role; no role is preselected", async () => {
    const created = { ...TECH, id: "00000000-0000-4000-8000-000000000003", login: "tech2" };
    const { sent, user } = setup([[ADMIN], [ADMIN, created]], [() => json(created, 201)]);
    await screen.findByText("admin");
    const roleSelect = screen.getByLabelText(t("iam.users.role")) as HTMLSelectElement;
    expect(roleSelect.value).toBe("");
    await user.type(screen.getByLabelText(t("iam.users.name")), " Техник Два ");
    await user.type(screen.getByLabelText(t("iam.users.login")), "tech2");
    await user.type(screen.getByLabelText(t("iam.users.password")), PASSWORD);
    expect((createButton() as HTMLButtonElement).disabled).toBe(true); // no role yet
    await user.selectOptions(roleSelect, "technician");
    await user.click(createButton());
    expect(await screen.findByRole("status")).toBeTruthy();
    expect(writes(sent)).toEqual([
      {
        method: "POST",
        path: "/api/v1/users",
        key: expect.stringMatching(/.+/),
        body: {
          display_name: "Техник Два",
          login: "tech2",
          role: "technician",
          password: PASSWORD,
        },
      },
    ]);
    expect(gets(sent)).toHaveLength(2); // the list is re-read
    expect((screen.getByLabelText(t("iam.users.password")) as HTMLInputElement).value).toBe("");
    expect(document.body.textContent).not.toContain(PASSWORD);
  });

  it("requires a name and the minimum password length before sending", async () => {
    const { sent, user } = setup([[ADMIN]]);
    await screen.findByText("admin");
    await user.type(screen.getByLabelText(t("iam.users.name")), "   ");
    await user.type(screen.getByLabelText(t("iam.users.login")), "tech2");
    await user.selectOptions(screen.getByLabelText(t("iam.users.role")), "technician");
    await user.type(screen.getByLabelText(t("iam.users.password")), PASSWORD);
    expect((createButton() as HTMLButtonElement).disabled).toBe(true);
    await user.type(screen.getByLabelText(t("iam.users.name")), "Техник");
    await user.clear(screen.getByLabelText(t("iam.users.password")));
    await user.type(screen.getByLabelText(t("iam.users.password")), "x".repeat(11));
    expect((createButton() as HTMLButtonElement).disabled).toBe(true);
    await user.type(screen.getByLabelText(t("iam.users.password")), "x");
    expect((createButton() as HTMLButtonElement).disabled).toBe(false);
    expect(writes(sent)).toHaveLength(0);
  });

  it("keeps the key when the same form is resent and takes a new one when it changes", async () => {
    const created = { ...TECH, login: "tech2" };
    const { sent, user } = setup(
      [[ADMIN]],
      [
        () => Promise.reject(new TypeError("network")),
        () => refusal("LOGIN_TAKEN", 409, "Логин уже занят."),
        () => json(created, 201),
      ],
    );
    await screen.findByText("admin");
    await fillForm(user);
    await user.click(createButton());
    expect(await screen.findByText(t("iam.users.unavailable"))).toBeTruthy();
    await user.click(createButton());
    expect(await screen.findByText("Логин уже занят.")).toBeTruthy();
    await user.type(screen.getByLabelText(t("iam.users.login")), "b");
    await user.click(createButton());
    await screen.findByRole("status");
    const keys = writes(sent).map((s) => s.key);
    expect(keys[0]).toBe(keys[1]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it("deactivates only after the confirmation", async () => {
    const { sent, user } = setup(
      [
        [ADMIN, TECH],
        [ADMIN, { ...TECH, active: false }],
      ],
      [() => json({ ...TECH, active: false })],
    );
    await screen.findByText("tech1");
    await user.click(within(row("tech1")).getByRole("button", { name: t("iam.users.deactivate") }));
    expect(writes(sent)).toHaveLength(0);
    expect(screen.getByText(t("iam.users.deactivateExplain"))).toBeTruthy();
    await user.click(screen.getByRole("button", { name: t("iam.users.cancel") }));
    expect(screen.queryByText(t("iam.users.deactivateExplain"))).toBeNull();
    await user.click(within(row("tech1")).getByRole("button", { name: t("iam.users.deactivate") }));
    await user.click(screen.getByRole("button", { name: t("iam.users.deactivateConfirm") }));
    expect(await within(row("tech1")).findByText(t("iam.users.inactive"))).toBeTruthy();
    expect(writes(sent)).toEqual([
      {
        method: "PATCH",
        path: `/api/v1/users/${TECH.id}`,
        key: expect.stringMatching(/.+/),
        body: { active: false },
      },
    ]);
  });

  it("shows LAST_ADMIN and keeps the key for the same change", async () => {
    const { sent, user } = setup(
      [[ADMIN]],
      [
        () => refusal("LAST_ADMIN", 409, "Нужен хотя бы один активный администратор."),
        () => refusal("LAST_ADMIN", 409, "Нужен хотя бы один активный администратор."),
      ],
    );
    await screen.findByText("admin");
    await user.click(screen.getByRole("button", { name: t("iam.users.deactivate") }));
    await user.click(screen.getByRole("button", { name: t("iam.users.deactivateConfirm") }));
    expect(await screen.findByText("Нужен хотя бы один активный администратор.")).toBeTruthy();
    expect(within(row("admin")).getByText(t("iam.users.active"))).toBeTruthy();
    await user.click(screen.getByRole("button", { name: t("iam.users.deactivateConfirm") }));
    await vi.waitFor(() => expect(writes(sent)).toHaveLength(2));
    expect(writes(sent)[0]!.key).toBe(writes(sent)[1]!.key);
  });

  it("changes the role on request and reactivates directly", async () => {
    const { sent, user } = setup(
      [
        [ADMIN, { ...TECH, active: false }],
        [ADMIN, { ...TECH, role: "clinic_admin", active: false }],
        [ADMIN, { ...TECH, role: "clinic_admin" }],
      ],
      [
        () => json({ ...TECH, role: "clinic_admin", active: false }),
        () => json({ ...TECH, role: "clinic_admin" }),
      ],
    );
    await screen.findByText("tech1");
    const select = within(row("tech1")).getByRole("combobox");
    expect(screen.queryByRole("button", { name: t("iam.users.applyRole") })).toBeNull();
    await user.selectOptions(select, "clinic_admin");
    expect(writes(sent)).toHaveLength(0); // choosing is not applying
    await user.click(screen.getByRole("button", { name: t("iam.users.applyRole") }));
    await vi.waitFor(() => expect(gets(sent)).toHaveLength(2));
    await user.click(within(row("tech1")).getByRole("button", { name: t("iam.users.reactivate") }));
    expect(await within(row("tech1")).findByText(t("iam.users.active"))).toBeTruthy();
    expect(writes(sent).map((s) => s.body)).toEqual([{ role: "clinic_admin" }, { active: true }]);
    expect(writes(sent)[0]!.key).not.toBe(writes(sent)[1]!.key);
  });

  it("shows the refusal when the requester is not a clinic admin", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => refusal("ROLE_FORBIDDEN", 403, "Недостаточно прав.")),
    );
    render(<UserAccounts client={createJudeClient("http://jude.test")} />);
    expect(await screen.findByText("Недостаточно прав.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
});
