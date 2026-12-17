// CT-FN-SCN-10 (with the FN-SCN-06 result and the FN-SCN-07 override, panel W02): the gate result
// as the server computed it; a warning is overridden only with every warned metric acknowledged,
// a reason of at least 10 characters and a category from the clinic's list; the outcome tag is
// recorded with nothing preselected, rescanned needing a category and the superseding scan of
// the same case; the server's refusals are shown and the key is kept for the same write.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { QualityGatePanel } from "./QualityGatePanel";

const SCAN = "00000000-0000-4000-8000-0000000000a1";
const OTHER = "00000000-0000-4000-8000-0000000000a2";
const CASE = "J-0000006D";
const JOB = "00000000-0000-4000-8000-0000000000b1";
const CATEGORIES = {
  config_version: 4,
  categories: [
    { code: "scan_ok_visually", name_ru: "Скан проверен визуально" },
    { code: "rescan_impossible", name_ru: "Повторный скан невозможен" },
  ],
};

function metric(name: string, value: number, threshold: number, action: string, result: string) {
  return { metric: name, value, threshold, action, result };
}

function gate(state: string, extra: object = {}) {
  return {
    scan_id: SCAN,
    case_id: CASE,
    state,
    job_id: JOB,
    config_version: 9,
    reason_code: null,
    override: null,
    per_metric:
      state === "pass" || state === "warn" || state === "block"
        ? [
            metric(
              "components",
              1,
              state === "pass" ? 1 : 0,
              state === "block" ? "block" : "warn",
              state === "pass" ? "pass" : state,
            ),
            metric("degenerate_faces", 0, 0, "block", "pass"),
          ]
        : null,
    ...extra,
  };
}

const OUTCOME = {
  scan_id: SCAN,
  case_id: CASE,
  tag: null,
  tagged_by: null,
  tagged_at: null,
  category: null,
  config_version: null,
  superseding_scan_id: null,
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, status = 422) {
  return json({ error: code, http_status: status, message_ru: `msg ${code}`, step: "CURRENT",
                gates: [], correlation_id: "c" }, status); // prettier-ignore
}

type Sent = { method: string; path: string; key: string | null; body: unknown };
type Reply = () => Response | Promise<Response>;

function setup(gates: object[], writes: Reply[] = [], extra: Record<string, Reply> = {}) {
  const sent: Sent[] = [];
  let g = 0;
  let w = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (extra[path]) return extra[path]!();
      if (path === "/api/v1/reason-categories") return json(CATEGORIES);
      if (path === `/api/v1/scans/${SCAN}/outcome` && request.method === "GET")
        return json(OUTCOME);
      if (path === `/api/v1/cases/${CASE}/contents`) {
        const scan = (id: string) => ({ type: "scan", id, version: 1, created_by: "u", created_by_name: null,
                                        created_at: "2026-12-17T08:00:00Z", original_sha: null }); // prettier-ignore
        return json({
          case: {},
          objects: [scan(SCAN), scan(OTHER), { ...scan("p1"), type: "prescription" }],
        });
      }
      if (path.startsWith("/api/v1/jobs/")) {
        return json({ job_id: JOB, type: "scan.gate.v1", status: "succeeded", attempts: 1, progress: null,
                      result: null, error_code: null, message_ru: null, step: null, correlation_id: "c",
                      created_at: "2026-12-17T08:00:00Z", finished_at: null }); // prettier-ignore
      }
      if (request.method === "GET") return json(gates[Math.min(g++, gates.length - 1)]);
      sent.push({ method: request.method, path, key: request.headers.get("Idempotency-Key"),
                  body: await request.clone().json() }); // prettier-ignore
      return writes[Math.min(w++, writes.length - 1)]!();
    }),
  );
  render(<QualityGatePanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return { sent, user: userEvent.setup() };
}

const radio = (key: "accepted" | "accepted_with_override" | "rescanned") =>
  screen.getByLabelText(t(`scn.outcome.tag.${key}`)) as HTMLInputElement;
const save = () => screen.getByRole("button", { name: t("scn.outcome.save") }) as HTMLButtonElement;
const overrideButton = () =>
  screen.getByRole("button", { name: t("scn.gate.override") }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("quality gate panel", () => {
  it("shows the result per metric and records accepted only after a pass", async () => {
    const tagged = {
      ...OUTCOME,
      tag: "accepted",
      tagged_by: "u",
      tagged_at: "2026-12-17T09:00:00Z",
    };
    const { sent, user } = setup([gate("pass")], [() => json(tagged)]);
    await screen.findByText(t("scn.gate.state.pass"));
    const row = within(document.querySelector('[data-metric="components"]') as HTMLElement);
    expect(row.getByText(t("scn.gate.metric.components"))).toBeTruthy();
    expect(row.getAllByRole("cell").map((c) => c.textContent)).toEqual([
      "1",
      "1",
      t("scn.gate.result.pass"),
    ]);
    expect(screen.queryByRole("button", { name: t("scn.gate.override") })).toBeNull();
    expect(
      [radio("accepted"), radio("accepted_with_override"), radio("rescanned")].map((r) => [
        r.checked,
        r.disabled,
      ]),
    ).toEqual([
      [false, false],
      [false, true],
      [false, false],
    ]);
    expect(save().disabled).toBe(true); // nothing chosen
    await user.click(radio("accepted"));
    await user.click(save());
    expect(
      await screen.findByText(t("scn.outcome.tag.accepted"), { selector: "[data-tag]" }),
    ).toBeTruthy();
    expect(sent).toEqual([
      {
        method: "PUT",
        path: `/api/v1/scans/${SCAN}/outcome`,
        key: expect.stringMatching(/.+/),
        body: { tag: "accepted" },
      },
    ]);
  });

  it("overrides a warning only with every metric acknowledged, a reason and a category", async () => {
    const override = { id: "o1", scan_id: SCAN, metrics: ["components"], category: "scan_ok_visually",
                       config_version: 4, created_by: "u", created_at: "2026-12-17T09:00:00Z",
                       outcome_tag: "accepted_with_override" }; // prettier-ignore
    const { sent, user } = setup(
      [gate("warn"), gate("warn", { override })],
      [() => json(override, 201)],
    );
    await screen.findByText(t("scn.gate.state.warn"));
    expect(radio("accepted").disabled).toBe(true); // a warning is accepted only through its override
    expect(radio("accepted_with_override").disabled).toBe(true);
    expect(overrideButton().disabled).toBe(true);
    await user.click(
      screen.getByLabelText(`${t("scn.gate.acknowledge")} ${t("scn.gate.metric.components")}`),
    );
    await user.type(screen.getByLabelText(t("scn.gate.reason")), "  короткая  "); // 8 once trimmed
    await user.type(screen.getByLabelText(t("scn.gate.reason")), "причина дефекта");
    expect(overrideButton().disabled).toBe(true); // no category yet
    await user.selectOptions(screen.getByLabelText(t("scn.gate.category")), "scan_ok_visually");
    expect(overrideButton().disabled).toBe(false);
    await user.click(
      screen.getByLabelText(`${t("scn.gate.acknowledge")} ${t("scn.gate.metric.components")}`),
    );
    expect(overrideButton().disabled).toBe(true); // every warned metric must stay acknowledged
    await user.click(
      screen.getByLabelText(`${t("scn.gate.acknowledge")} ${t("scn.gate.metric.components")}`),
    );
    await user.click(overrideButton());
    expect(await screen.findByText(t("scn.gate.overridden"), { exact: false })).toBeTruthy();
    expect(sent[0]).toEqual({
      method: "POST",
      path: `/api/v1/scans/${SCAN}/gate-override`,
      key: expect.stringMatching(/.+/),
      body: {
        metrics: ["components"],
        reason: "короткая  причина дефекта",
        category: "scan_ok_visually",
      },
    });
    expect(screen.queryByRole("button", { name: t("scn.gate.override") })).toBeNull();
    expect(radio("accepted_with_override").disabled).toBe(false);
    expect(radio("accepted").disabled).toBe(true);
  });

  it("shows the override's refusal and keeps the key for the same override", async () => {
    const { sent, user } = setup([gate("warn")], [() => refusal("REASON_TOO_SHORT"),
                                                  () => Promise.reject(new TypeError("net"))]); // prettier-ignore
    await screen.findByText(t("scn.gate.state.warn"));
    await user.click(
      screen.getByLabelText(`${t("scn.gate.acknowledge")} ${t("scn.gate.metric.components")}`),
    );
    await user.type(screen.getByLabelText(t("scn.gate.reason")), "достаточно длинная причина");
    await user.selectOptions(screen.getByLabelText(t("scn.gate.category")), "rescan_impossible");
    await user.click(overrideButton());
    expect(await screen.findByText("msg REASON_TOO_SHORT")).toBeTruthy();
    await user.click(overrideButton());
    expect(await screen.findByText(t("scn.gate.unavailable"))).toBeTruthy();
    expect(sent).toHaveLength(2);
    expect(sent[0]!.key).toBe(sent[1]!.key);
  });

  it("a block allows no override, no acceptance, only rescanned", async () => {
    setup([gate("block")]);
    await screen.findByText(t("scn.gate.state.block"));
    expect(screen.queryByRole("button", { name: t("scn.gate.override") })).toBeNull();
    expect([
      radio("accepted").disabled,
      radio("accepted_with_override").disabled,
      radio("rescanned").disabled,
    ]).toEqual([true, true, false]);
  });

  it("records rescanned with a category and another scan of the case", async () => {
    const tagged = {
      ...OUTCOME,
      tag: "rescanned",
      category: "rescan_impossible",
      superseding_scan_id: OTHER,
    };
    const { sent, user } = setup([gate("block")], [() => json(tagged)]);
    await screen.findByText(t("scn.gate.state.block"));
    await user.click(radio("rescanned"));
    expect(save().disabled).toBe(true);
    await user.selectOptions(screen.getByLabelText(t("scn.gate.category")), "rescan_impossible");
    expect(save().disabled).toBe(true); // no superseding scan yet
    const scans = await screen.findByLabelText(t("scn.outcome.superseding"));
    await screen.findByRole("option", { name: OTHER });
    expect(
      within(scans)
        .getAllByRole("option")
        .map((o) => (o as HTMLOptionElement).value),
    ).toEqual(["", OTHER]);
    await user.selectOptions(scans, OTHER);
    await user.click(save());
    expect(await screen.findByText(OTHER, { selector: "code" })).toBeTruthy();
    expect(sent[0]!.body).toEqual({
      tag: "rescanned",
      category: "rescan_impossible",
      superseding_scan_id: OTHER,
    });
  });

  it("before the gate has a result there is no outcome to record", async () => {
    setup([gate("failed", { reason_code: "CONFIG_NOT_SET", job_id: JOB })]);
    expect(await screen.findByText(t("scn.gate.notConfigured"), { exact: false })).toBeTruthy();
    expect(screen.getByText(t("scn.outcome.afterGate"))).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("follows a pending gate and reloads when it is done", async () => {
    setup([gate("pending", { per_metric: null }), gate("pass")]);
    expect(await screen.findByText(t("scn.gate.state.pass"))).toBeTruthy();
  });

  it("without configured categories no override or rescanned can be completed", async () => {
    setup([gate("warn")], [], {
      "/api/v1/reason-categories": () => refusal("CONFIG_NOT_SET", 409),
    });
    await screen.findByText(t("scn.gate.state.warn"));
    expect((await screen.findAllByText("msg CONFIG_NOT_SET")).length).toBeGreaterThan(0);
    expect(screen.queryByLabelText(t("scn.gate.category"))).toBeNull();
    expect(overrideButton().disabled).toBe(true);
  });

  it("shows a refusal of the screen", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => refusal("ROLE_FORBIDDEN", 403)),
    );
    render(<QualityGatePanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
    expect(await screen.findByText("msg ROLE_FORBIDDEN")).toBeTruthy();
  });
});
