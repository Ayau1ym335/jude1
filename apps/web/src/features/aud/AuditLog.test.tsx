// CT-FN-AUD-04: the admin inspects who did what. The view sends exactly the chosen filters (the
// days as inclusive UTC instants of the clinic's zone), shows the server's total for them (the
// CSV's row count, FN-AUD-05) and pages newest first; refusals are the server's.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { AuditLog } from "./AuditLog";

const ADMIN_ID = "00000000-0000-4000-8000-000000000001";
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
const ACCOUNTS = [
  {
    id: ADMIN_ID,
    display_name: "Админ клиники",
    login: "admin",
    role: "clinic_admin",
    active: true,
    created_at: "2026-12-10T08:00:00Z",
  },
];

function event(seq: number, extra: object = {}) {
  return {
    seq,
    at_utc: "2026-12-14T06:30:00Z",
    type: "case.created",
    user_id: ADMIN_ID,
    role: "clinic_admin",
    object_type: "case",
    object_id: "J-0000005Q",
    object_version: 1,
    case_id: "J-0000005Q",
    ui_session_id: null,
    summary_before: null,
    summary_after: { clinic_ref_set: true },
    hash: "ab".repeat(32),
    ...extra,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Reply = (url: URL) => Response | Promise<Response>;

function setup(audit: Reply, settings: Reply = () => json(SETTINGS)) {
  const queries: URLSearchParams[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/v1/display-settings") return settings(url);
      if (url.pathname === "/api/v1/users") return json(ACCOUNTS);
      expect(url.pathname).toBe("/api/v1/audit");
      queries.push(url.searchParams);
      return audit(url);
    }),
  );
  render(<AuditLog client={createJudeClient("http://jude.test")} />);
  return { queries, user: userEvent.setup() };
}

const page = (items: object[], total: number, p = 1) =>
  json({ items, total, page: p, page_size: 50 });
const asObject = (q: URLSearchParams) => Object.fromEntries(q.entries());

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("audit log view", () => {
  it("shows the rows with time in the clinic's zone, actor name, object and summaries", async () => {
    const { queries } = setup(() =>
      page(
        [event(2), event(1, { user_id: null, role: null, case_id: null, object_version: null })],
        2,
      ),
    );
    expect(await screen.findByText(`${t("aud.log.total")} 2`)).toBeTruthy();
    expect(asObject(queries[0]!)).toEqual({ page: "1", page_size: "50" }); // no filter
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows.map((r) => r.getAttribute("data-seq"))).toEqual(["2", "1"]);
    const first = within(rows[0]!);
    expect(await first.findByText("2026-12-14 11:30 (UTC+05:00)")).toBeTruthy();
    expect(await first.findByText("Админ клиники (admin)")).toBeTruthy();
    expect(first.getByText("case J-0000005Q v1")).toBeTruthy();
    expect(first.getByRole("link", { name: "J-0000005Q" }).getAttribute("href")).toBe(
      "/cases/J-0000005Q/case",
    );
    expect(first.getByText('{"clinic_ref_set":true}')).toBeTruthy();
    const second = within(rows[1]!);
    expect(second.getByText(t("aud.log.system"))).toBeTruthy();
    expect(rows[1]!.querySelectorAll("td")[5]!.textContent).toBe("case J-0000005Q");
    expect(second.queryByRole("link")).toBeNull();
  });

  it("sends exactly the chosen filters, the days as the clinic's inclusive UTC range", async () => {
    const { queries, user } = setup(() => page([event(1)], 1));
    await screen.findByText(`${t("aud.log.total")} 1`);
    await user.type(screen.getByLabelText(t("aud.log.case")), " j-0000005q ");
    await user.selectOptions(await screen.findByLabelText(t("aud.log.user")), ADMIN_ID);
    await user.type(screen.getByLabelText(t("aud.log.type")), "case.created");
    await user.type(screen.getByLabelText(t("aud.log.from")), "2026-12-01");
    await user.type(screen.getByLabelText(t("aud.log.to")), "2026-12-14");
    expect(queries).toHaveLength(1); // typing is not filtering
    await user.click(screen.getByRole("button", { name: t("aud.log.apply") }));
    await vi.waitFor(() => expect(queries).toHaveLength(2));
    expect(asObject(queries[1]!)).toEqual({
      case_id: "J-0000005Q",
      user_id: ADMIN_ID,
      type: "case.created",
      at_from: "2026-11-30T19:00:00.000000Z",
      at_to: "2026-12-14T18:59:59.999999Z",
      page: "1",
      page_size: "50",
    });
    await user.click(screen.getByRole("button", { name: t("aud.log.reset") }));
    await vi.waitFor(() => expect(queries).toHaveLength(3));
    expect(asObject(queries[2]!)).toEqual({ page: "1", page_size: "50" });
    expect((screen.getByLabelText(t("aud.log.case")) as HTMLInputElement).value).toBe("");
  });

  it("pages newest first with the same filter and the server's total", async () => {
    const { queries, user } = setup((url) => {
      const p = Number(url.searchParams.get("page"));
      return page([event(121 - (p - 1) * 50)], 120, p);
    });
    await screen.findByText(`${t("aud.log.total")} 120`);
    const newer = screen.getByRole("button", { name: t("aud.log.newer") }) as HTMLButtonElement;
    const older = screen.getByRole("button", { name: t("aud.log.older") }) as HTMLButtonElement;
    expect(newer.disabled).toBe(true);
    expect(screen.getByText(`${t("aud.log.page")} 1 / 3`)).toBeTruthy();
    await user.type(screen.getByLabelText(t("aud.log.type")), "case.created");
    await user.click(screen.getByRole("button", { name: t("aud.log.apply") }));
    await vi.waitFor(() => expect(queries).toHaveLength(2));
    await user.click(older);
    await user.click(older);
    expect(await screen.findByText(`${t("aud.log.page")} 3 / 3`)).toBeTruthy();
    expect(older.disabled).toBe(true);
    expect(queries.map((q) => [q.get("page"), q.get("type")])).toEqual([
      ["1", null],
      ["1", "case.created"],
      ["2", "case.created"],
      ["3", "case.created"],
    ]);
    await user.click(newer);
    await vi.waitFor(() => expect(queries.at(-1)!.get("page")).toBe("2"));
    await user.click(screen.getByRole("button", { name: t("aud.log.apply") }));
    await vi.waitFor(() => expect(queries.at(-1)!.get("page")).toBe("1")); // a new filter
  });

  it("an empty result shows a zero total and no table", async () => {
    setup(() => page([], 0));
    expect(await screen.findByText(`${t("aud.log.total")} 0`)).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("does not filter by days without the clinic's zone", async () => {
    const unset = {
      error: "CONFIG_NOT_SET",
      http_status: 409,
      message_ru: "Конфигурация не задана.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { queries, user } = setup(
      () => page([event(1)], 1),
      () => json(unset, 409),
    );
    await screen.findByText(`${t("aud.log.total")} 1`);
    const apply = screen.getByRole("button", { name: t("aud.log.apply") }) as HTMLButtonElement;
    expect(apply.disabled).toBe(false); // other filters still work
    await user.type(screen.getByLabelText(t("aud.log.from")), "2026-12-01");
    expect(apply.disabled).toBe(true);
    expect(screen.getByText(t("aud.log.zonePending"))).toBeTruthy();
    await user.click(apply);
    expect(queries).toHaveLength(1);
  });

  it("shows the server's refusal of a filter or of the requester", async () => {
    const invalid = {
      error: "INVALID_FILTER",
      http_status: 422,
      message_ru: "Недопустимый фильтр.",
      step: "CURRENT",
      gates: [
        {
          code: "INVALID_FILTER",
          detail: "type",
          message_ru: "Неизвестный тип события",
          step: "CURRENT",
        },
      ],
      correlation_id: "c",
    };
    const { user } = setup((url) =>
      url.searchParams.get("type") ? json(invalid, 422) : page([event(1)], 1),
    );
    await screen.findByText(`${t("aud.log.total")} 1`);
    await user.type(screen.getByLabelText(t("aud.log.type")), "no.such");
    await user.click(screen.getByRole("button", { name: t("aud.log.apply") }));
    expect(await screen.findByText("Неизвестный тип события")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("says when the server cannot be reached", async () => {
    setup(() => Promise.reject(new TypeError("network")));
    expect(await screen.findByText(t("aud.log.unavailable"))).toBeTruthy();
  });
});
