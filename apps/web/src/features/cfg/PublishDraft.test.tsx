// CT-FN-CFG-02: publishing the draft makes version n+1 as the server decides it: in force, or
// waiting for a second person after a controlled change (DEC-020); its diff hash and the number
// of approvals flagged for re-approval (FR-141) are shown. Publishing needs a confirmation,
// carries If-Match and an Idempotency-Key kept across retries, and refusals are the server's.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import served from "../../../../../packages/contracts/fixtures/config_schema.json";
import { t } from "../../i18n";
import { ConfigDraft } from "./ConfigDraft";
import { sectionLabel } from "./labels";

const NAMES = Object.keys(served.properties.sections.properties);
const SHA = "c3".repeat(32);

function draft(revision: number, changed: Record<string, unknown> = {}) {
  return {
    id: "d1",
    base_version: 4,
    revision,
    document: {
      schema: "config/1",
      test_only: false,
      sections: { ...Object.fromEntries(NAMES.map((n) => [n, "NOT_SET"])), ...changed },
    },
    changed_sections: Object.keys(changed),
  };
}

const PUBLISHED = {
  version: 5,
  state: "active",
  diff_sha: SHA,
  controlled: true,
  changed_sections: ["quality_gate", "time_zone"],
  reapproval_flagged: 3,
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, status: number, details: string[] = []) {
  return json(
    {
      error: code,
      http_status: status,
      message_ru: `msg ${code}`,
      step: "CURRENT",
      gates: details.map((detail) => ({
        code,
        detail,
        message_ru: `gate ${detail}`,
        step: "CURRENT",
      })),
      correlation_id: "c",
    },
    status,
  );
}

type Sent = { path: string; key: string | null; ifMatch: string | null; body: unknown };
type Reply = () => Response | Promise<Response>;

function setup(drafts: Reply[], writes: Reply[]) {
  const sent: Sent[] = [];
  let d = 0;
  let w = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/config/schema") return json(served);
      if (request.method === "GET") return drafts[Math.min(d++, drafts.length - 1)]!();
      sent.push({
        path,
        key: request.headers.get("Idempotency-Key"),
        ifMatch: request.headers.get("If-Match"),
        body: await request.clone().json(),
      });
      return writes[Math.min(w++, writes.length - 1)]!();
    }),
  );
  render(<ConfigDraft client={createJudeClient("http://jude.test")} />);
  return { sent, user: userEvent.setup() };
}

const CHANGED = {
  quality_gate: { metrics: [{ metric: "components", threshold: 1, action: "block" }] },
  time_zone: "UTC",
};
const panel = () => within(screen.getByRole("region", { name: t("cfg.publish.title") }));
const ask = () => panel().getByRole("button", { name: t("cfg.publish.ask") });
const confirm = () => panel().getByRole("button", { name: t("cfg.publish.confirm") });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("publish configuration", () => {
  it("lists the changed sections and publishes only after the confirmation", async () => {
    const { sent, user } = setup([() => json(draft(6, CHANGED))], [() => json(PUBLISHED, 201)]);
    await screen.findByText(`${t("cfg.revision")} 6`);
    const changed = panel().getByRole("list", { name: t("cfg.publish.changed") });
    expect(
      within(changed)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([sectionLabel("quality_gate"), sectionLabel("time_zone")]);
    await user.click(ask());
    expect(sent).toHaveLength(0);
    await user.click(panel().getByRole("button", { name: t("cfg.cancel") }));
    expect(panel().queryByText(t("cfg.publish.explain"))).toBeNull();
    await user.click(ask());
    await user.type(panel().getByLabelText(t("cfg.publish.comment")), "  новый порог  ");
    await user.click(confirm());
    const result = await screen.findByRole("region", { name: `${t("cfg.published.title")} 5` });
    expect(sent).toEqual([
      {
        path: "/api/v1/config/draft/publish",
        key: expect.stringMatching(/.+/),
        ifMatch: '"6"',
        body: { comment: "новый порог" },
      },
    ]);
    const r = within(result);
    expect(r.getByText(t("cfg.published.active"))).toBeTruthy();
    expect(r.getByText(SHA)).toBeTruthy();
    expect(result.querySelector("[data-controlled]")!.textContent).toBe(t("cfg.yes"));
    expect(result.querySelector("[data-reapproval]")!.textContent).toBe("3");
    expect(
      r.getByText(`${sectionLabel("quality_gate")}, ${sectionLabel("time_zone")}`),
    ).toBeTruthy();
    expect(screen.getByText(t("cfg.noDraft"))).toBeTruthy(); // the draft is gone
    expect(screen.queryByText(`${t("cfg.revision")} 6`)).toBeNull();
  });

  it("says a controlled change waits for a second person; no comment sends none", async () => {
    const { sent, user } = setup(
      [() => json(draft(2, CHANGED))],
      [() => json({ ...PUBLISHED, state: "pending_approval", reapproval_flagged: 0 }, 201)],
    );
    await screen.findByText(`${t("cfg.revision")} 2`);
    await user.click(ask());
    await user.type(panel().getByLabelText(t("cfg.publish.comment")), "   ");
    await user.click(confirm());
    expect(await screen.findByText(t("cfg.published.pending"))).toBeTruthy();
    expect(screen.queryByText(t("cfg.published.active"))).toBeNull();
    expect(sent[0]!.body).toEqual({});
  });

  it("a new draft after publishing clears the result", async () => {
    const { user } = setup(
      [() => json(draft(2, CHANGED))],
      [() => json(PUBLISHED, 201), () => json(draft(1), 201)],
    );
    await screen.findByText(`${t("cfg.revision")} 2`);
    await user.click(ask());
    await user.click(confirm());
    await screen.findByText(t("cfg.published.active"));
    await user.click(screen.getByRole("button", { name: t("cfg.open") }));
    await screen.findByText(`${t("cfg.revision")} 1`);
    expect(screen.queryByText(t("cfg.published.active"))).toBeNull();
  });

  it("an old result does not come back when the next draft is gone on reload", async () => {
    const { user } = setup(
      [() => json(draft(2, CHANGED)), () => refusal("NOT_FOUND", 404)],
      [
        () => json(PUBLISHED, 201),
        () => json(draft(1), 201),
        () => refusal("VERSION_CONFLICT", 409),
      ],
    );
    await screen.findByText(`${t("cfg.revision")} 2`);
    await user.click(ask());
    await user.click(confirm());
    await screen.findByText(t("cfg.published.active"));
    await user.click(screen.getByRole("button", { name: t("cfg.open") }));
    await screen.findByText(`${t("cfg.revision")} 1`);
    const tz = within(screen.getByRole("region", { name: sectionLabel("time_zone") }));
    await user.click(tz.getByRole("button", { name: t("cfg.fill") }));
    await user.type(tz.getByRole("textbox"), "UTC");
    await user.click(tz.getByRole("button", { name: t("cfg.save") }));
    await user.click(await tz.findByRole("button", { name: t("cfg.reload") }));
    await screen.findByText(t("cfg.noDraft")); // someone else published that draft
    expect(screen.queryByText(t("cfg.published.active"))).toBeNull();
  });

  it("says when nothing differs from the active version", async () => {
    setup([() => json(draft(1))], []);
    expect(await screen.findByText(t("cfg.publish.noChanges"))).toBeTruthy();
    expect(panel().queryByRole("list")).toBeNull();
  });

  it("limits the comment to the server's length", async () => {
    const { user } = setup([() => json(draft(1, CHANGED))], []);
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(ask());
    const box = panel().getByLabelText(t("cfg.publish.comment"));
    await user.click(box);
    await user.paste("я".repeat(500));
    expect((confirm() as HTMLButtonElement).disabled).toBe(false);
    await user.paste("я");
    expect((confirm() as HTMLButtonElement).disabled).toBe(true);
    expect(panel().getByText(`${t("cfg.publish.commentTooLong")} 500`)).toBeTruthy();
  });

  it("shows the refused places, keeps the key for the same publication and renews it on change", async () => {
    const { sent, user } = setup(
      [() => json(draft(3, CHANGED))],
      [
        () => refusal("PRIVACY_RECORD_REQUIRED", 422, ["/sections/privacy_records"]),
        () => Promise.reject(new TypeError("network")),
        () => refusal("PRIVACY_RECORD_REQUIRED", 422, ["/sections/privacy_records"]),
      ],
    );
    await screen.findByText(`${t("cfg.revision")} 3`);
    await user.click(ask());
    await user.click(confirm());
    expect(await panel().findByText("msg PRIVACY_RECORD_REQUIRED")).toBeTruthy();
    expect(panel().getByLabelText(t("cfg.refusedPlaces")).textContent).toBe(
      sectionLabel("privacy_records"),
    );
    await user.click(confirm());
    expect(await panel().findByText(t("cfg.unavailable"))).toBeTruthy();
    await user.type(panel().getByLabelText(t("cfg.publish.comment")), "x");
    await user.click(confirm());
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    expect(sent[0]!.key).toBe(sent[1]!.key);
    expect(sent[2]!.key).not.toBe(sent[1]!.key);
  });

  it("after a conflict reloads the draft and publishes its new revision", async () => {
    const { sent, user } = setup(
      [() => json(draft(3, CHANGED)), () => json(draft(9, CHANGED))],
      [() => refusal("VERSION_CONFLICT", 409), () => json(PUBLISHED, 201)],
    );
    await screen.findByText(`${t("cfg.revision")} 3`);
    await user.click(ask());
    await user.click(confirm());
    await user.click(await panel().findByRole("button", { name: t("cfg.reload") }));
    await screen.findByText(`${t("cfg.revision")} 9`);
    await user.click(confirm()); // the confirmation step stays open over the reload
    await screen.findByText(t("cfg.published.active"));
    expect(sent.map((s) => s.ifMatch)).toEqual(['"3"', '"9"']);
  });
});
