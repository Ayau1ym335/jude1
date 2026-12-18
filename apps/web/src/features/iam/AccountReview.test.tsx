// CT-FN-IAM-06: the account review panel shows the server's status (banner while overdue: no
// review yet or more than 92 days), records a review with an optional comment (key kept on
// retry), and lists the earlier reviews; refusals are the server's.
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { AccountReview } from "./AccountReview";

const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};

function status(days: number | null, overdue: boolean) {
  return {
    last_reviewed_at: days === null ? null : "2026-09-01T08:00:00Z",
    days_since: days,
    overdue,
    overdue_after_days: 92,
  };
}

const REVIEW = {
  review_id: "r1",
  at_utc: "2026-09-01T08:00:00Z",
  reviewer: "00000000-0000-4000-8000-000000000001",
  reviewer_name: "Админ клиники",
  comment: "Q3",
  users: [
    { id: "u1", display_name: "A", login: "admin1", role: "clinic_admin", last_login_at: null },
    { id: "u2", display_name: "B", login: "tech1", role: "technician", last_login_at: null },
  ],
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Reply = () => Response | Promise<Response>;

function setup(gets: object[], posts: Reply[] = []) {
  const sent: { key: string | null; body: unknown }[] = [];
  let g = 0;
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      expect(path).toBe("/api/v1/users/reviews");
      if (request.method === "POST") {
        sent.push({
          key: request.headers.get("Idempotency-Key"),
          body: await request.clone().json(),
        });
        return posts[Math.min(p++, posts.length - 1)]!();
      }
      return json(gets[Math.min(g++, gets.length - 1)]);
    }),
  );
  render(<AccountReview client={createJudeClient("http://jude.test")} />);
  return { sent, user: userEvent.setup() };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("account review", () => {
  it("shows the overdue banner while no review exists, then records one", async () => {
    const { sent, user } = setup(
      [
        { status: status(null, true), reviews: [] },
        { status: status(0, false), reviews: [REVIEW] },
      ],
      [() => json(REVIEW, 201)],
    );
    expect(await screen.findByText(t("iam.review.overdue"))).toBeTruthy();
    expect(screen.getByText(t("iam.review.never"))).toBeTruthy();
    await user.type(screen.getByLabelText(t("iam.review.comment")), "  Q3  ");
    await user.click(screen.getByRole("button", { name: t("iam.review.record") }));
    expect(await screen.findByText(`${t("iam.review.daysSince")} 0`)).toBeTruthy();
    expect(screen.queryByText(t("iam.review.overdue"))).toBeNull();
    expect(sent).toEqual([{ key: expect.stringMatching(/.+/), body: { comment: "Q3" } }]);
    const row = document.querySelector('[data-review="r1"]') as HTMLElement;
    expect(row.textContent).toContain("Админ клиники");
    expect(row.textContent).toContain("2");
    expect(await screen.findByText("2026-09-01 13:00 (UTC+05:00)")).toBeTruthy();
  });

  it("shows the banner after 92 days and not before", async () => {
    setup([{ status: status(93, true), reviews: [REVIEW] }]);
    expect(await screen.findByText(t("iam.review.overdue"))).toBeTruthy();
    cleanup();
    setup([{ status: status(92, false), reviews: [REVIEW] }]);
    expect(await screen.findByText(`${t("iam.review.daysSince")} 92`)).toBeTruthy();
    expect(screen.queryByText(t("iam.review.overdue"))).toBeNull();
  });

  it("an empty comment is not sent and the key is kept on retry", async () => {
    const { sent, user } = setup(
      [{ status: status(5, false), reviews: [REVIEW] }],
      [() => Promise.reject(new TypeError("net")), () => json(REVIEW, 201)],
    );
    await screen.findByText(`${t("iam.review.daysSince")} 5`);
    await user.click(screen.getByRole("button", { name: t("iam.review.record") }));
    expect(await screen.findByText(t("iam.review.unavailable"))).toBeTruthy();
    await user.click(screen.getByRole("button", { name: t("iam.review.record") }));
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[0]!.body).toEqual({});
    expect(sent[0]!.key).toBe(sent[1]!.key);
  });

  it("limits the comment and shows a refusal of the screen", async () => {
    const { user } = setup([{ status: status(5, false), reviews: [] }]);
    await screen.findByText(`${t("iam.review.daysSince")} 5`);
    await user.click(screen.getByLabelText(t("iam.review.comment")));
    await user.paste("я".repeat(501));
    expect(
      (screen.getByRole("button", { name: t("iam.review.record") }) as HTMLButtonElement).disabled,
    ).toBe(true);
    cleanup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        json(
          {
            error: "ROLE_FORBIDDEN",
            http_status: 403,
            message_ru: "Недостаточно прав.",
            step: "CURRENT",
            gates: [],
            correlation_id: "c",
          },
          403,
        ),
      ),
    );
    render(<AccountReview client={createJudeClient("http://jude.test")} />);
    expect(await screen.findByText("Недостаточно прав.")).toBeTruthy();
  });
});
