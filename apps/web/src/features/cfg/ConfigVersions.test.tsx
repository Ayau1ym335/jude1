// CT-FN-CFG-03: a controlled change waiting for a second person is approved or refused by
// another user; the publisher's own attempt is refused by the server (SELF_APPROVAL_FORBIDDEN)
// and shown. Nothing is preselected, a refusal needs a reason, and each decision carries an
// Idempotency-Key kept across retries. The change is shown section by section, NOT_SET as such.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { ConfigVersions } from "./ConfigVersions";
import { sectionLabel } from "./labels";

const SETTINGS = {
  config_version: 4,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
const SHA = "d4".repeat(32);

function version(n: number, state: string, extra: object = {}) {
  return {
    version: n,
    state,
    test_only: false,
    controlled: true,
    diff_sha: SHA,
    changed_sections: ["quality_gate"],
    comment: null,
    published_by: "00000000-0000-4000-8000-000000000002",
    published_at: "2026-12-14T05:00:00Z",
    base_version: n - 1,
    decided_by: null,
    decided_at: null,
    decision_reason: null,
    ...extra,
  };
}

const DIFF = {
  quality_gate: {
    from: "NOT_SET",
    to: { metrics: [{ metric: "components", threshold: 1, action: "block" }] },
  },
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, status: number) {
  return json(
    {
      error: code,
      http_status: status,
      message_ru: `msg ${code}`,
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    },
    status,
  );
}

type Sent = { path: string; key: string | null; body: unknown };
type Reply = () => Response | Promise<Response>;

function setup(
  lists: object[][],
  posts: Reply[] = [],
  detail: Reply = () => json({ ...version(5, "pending_approval"), diff: DIFF }),
) {
  const sent: Sent[] = [];
  const gets: string[] = [];
  let l = 0;
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      if (request.method === "POST") {
        sent.push({
          path,
          key: request.headers.get("Idempotency-Key"),
          body: await request.clone().json(),
        });
        return posts[Math.min(p++, posts.length - 1)]!();
      }
      gets.push(path);
      if (path === "/api/v1/config/versions") return json(lists[Math.min(l++, lists.length - 1)]);
      return detail();
    }),
  );
  render(<ConfigVersions client={createJudeClient("http://jude.test")} />);
  return { sent, gets, user: userEvent.setup() };
}

const LIST = [
  version(5, "pending_approval", { comment: "новый порог" }),
  version(4, "active", { controlled: false, changed_sections: ["time_zone"] }),
];
const row = (n: number) =>
  screen.getAllByRole("row").find((r) => r.getAttribute("data-version") === String(n))!;
const send = () =>
  screen.getByRole("button", { name: t("cfg.versions.send") }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("configuration versions", () => {
  it("lists the versions with state, controlled flag, sections, time and comment", async () => {
    setup([LIST]);
    await screen.findByText("новый порог");
    const pending = within(row(5));
    expect(pending.getByText(t("cfg.versions.state.pending"))).toBeTruthy();
    expect(pending.getByText(t("cfg.yes"))).toBeTruthy();
    expect(pending.getByText(sectionLabel("quality_gate"))).toBeTruthy();
    expect(await pending.findByText("2026-12-14 10:00 (UTC+05:00)")).toBeTruthy();
    expect(pending.getByRole("button", { name: t("cfg.versions.review") })).toBeTruthy();
    const active = within(row(4));
    expect(active.getByText(t("cfg.versions.state.active"))).toBeTruthy();
    expect(active.getByRole("button", { name: t("cfg.versions.show") })).toBeTruthy();
  });

  it("shows the change section by section and decides nothing for a decided version", async () => {
    const { user } = setup([LIST], [], () => json({ ...version(4, "active"), diff: DIFF }));
    await screen.findByText("новый порог");
    await user.click(within(row(4)).getByRole("button", { name: t("cfg.versions.show") }));
    const panel = await screen.findByRole("region", { name: `${t("cfg.versions.version")} 4` });
    const change = within(panel)
      .getByRole("rowheader", { name: sectionLabel("quality_gate") })
      .closest("tr")!;
    const cells = within(change).getAllByRole("cell");
    expect(cells[0]!.textContent).toBe(t("cfg.state.notSet"));
    expect(cells[1]!.textContent).toBe(JSON.stringify(DIFF.quality_gate.to));
    expect(within(panel).getByText(SHA)).toBeTruthy();
    expect(within(panel).queryByRole("radio")).toBeNull();
  });

  it("approves with nothing preselected, then shows the result and reloads", async () => {
    const decided = { version: 5, state: "active", diff_sha: SHA, reapproval_flagged: 2 };
    const { sent, gets, user } = setup(
      [LIST, [version(5, "active"), version(4, "superseded")]],
      [() => json(decided)],
    );
    await screen.findByText("новый порог");
    await user.click(within(row(5)).getByRole("button", { name: t("cfg.versions.review") }));
    await screen.findByText(t("cfg.versions.decideExplain"));
    const radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((r) => r.checked)).toEqual([false, false]);
    expect(send().disabled).toBe(true);
    await user.click(screen.getByLabelText(t("cfg.versions.approve")));
    expect(send().disabled).toBe(false);
    await user.click(send());
    const status = await screen.findByText(t("cfg.versions.decided.active"), { exact: false });
    expect(status.textContent).toContain(`${t("cfg.published.reapproval")}: 2`);
    expect(sent).toEqual([
      {
        path: "/api/v1/config/versions/5/approve",
        key: expect.stringMatching(/.+/),
        body: { decision: "approve" },
      },
    ]);
    expect(gets.filter((g) => g === "/api/v1/config/versions")).toHaveLength(2);
    expect(within(row(5)).getByText(t("cfg.versions.state.active"))).toBeTruthy();
    expect(screen.queryByText(t("cfg.versions.decideExplain"))).toBeNull();
  });

  it("a refusal needs a reason within the server's length", async () => {
    const { sent, user } = setup(
      [
        LIST,
        [version(5, "refused", { decision_reason: "порог не согласован" }), version(4, "active")],
      ],
      [() => json({ version: 5, state: "refused", diff_sha: SHA, reapproval_flagged: 0 })],
    );
    await screen.findByText("новый порог");
    await user.click(within(row(5)).getByRole("button", { name: t("cfg.versions.review") }));
    await user.click(await screen.findByLabelText(t("cfg.versions.refuse")));
    expect(send().disabled).toBe(true);
    const box = screen.getByLabelText(t("cfg.versions.reasonRequired"));
    await user.type(box, "   ");
    expect(send().disabled).toBe(true);
    await user.click(box);
    await user.paste("я".repeat(501));
    expect(send().disabled).toBe(true);
    expect(screen.getByText(`${t("cfg.versions.reasonTooLong")} 500`)).toBeTruthy();
    await user.clear(box);
    await user.type(box, " порог не согласован ");
    await user.click(send());
    expect(
      await screen.findByText(t("cfg.versions.decided.refused"), { exact: false }),
    ).toBeTruthy();
    expect(sent[0]!.body).toEqual({ decision: "refuse", reason: "порог не согласован" });
    expect(screen.getByText("порог не согласован")).toBeTruthy();
  });

  it("shows the publisher's refusal and keeps the key for the same decision", async () => {
    const { sent, user } = setup(
      [LIST],
      [
        () => refusal("SELF_APPROVAL_FORBIDDEN", 403),
        () => Promise.reject(new TypeError("network")),
        () => refusal("VERSION_CONFLICT", 409),
      ],
    );
    await screen.findByText("новый порог");
    await user.click(within(row(5)).getByRole("button", { name: t("cfg.versions.review") }));
    await user.click(await screen.findByLabelText(t("cfg.versions.approve")));
    await user.click(send());
    expect(await screen.findByText("msg SELF_APPROVAL_FORBIDDEN")).toBeTruthy();
    await user.click(send());
    expect(await screen.findByText(t("cfg.unavailable"))).toBeTruthy();
    await user.type(screen.getByLabelText(t("cfg.versions.reason")), "ok");
    await user.click(send());
    expect(await screen.findByText("msg VERSION_CONFLICT")).toBeTruthy();
    expect(sent[0]!.key).toBe(sent[1]!.key);
    expect(sent[2]!.key).not.toBe(sent[1]!.key);
    expect(sent[2]!.body).toEqual({ decision: "approve", reason: "ok" });
  });

  it("says when nothing has been published and shows a refusal of the screen", async () => {
    setup([[]]);
    expect(await screen.findByText(t("cfg.versions.none"))).toBeTruthy();
    cleanup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => refusal("ROLE_FORBIDDEN", 403)),
    );
    render(<ConfigVersions client={createJudeClient("http://jude.test")} />);
    expect(await screen.findByText("msg ROLE_FORBIDDEN")).toBeTruthy();
  });
});
