// CT-FN-SCN-11: the cleanup panel shows the recorded ops and the prepared scan as the server has
// them (with every op disabled the prepared scan is the scan in mm); faces selected on the current
// mesh are removed as an op (ids ascending, distinct); ops are disabled, enabled and undone through
// the server, whose refusals are shown; each change keeps its Idempotency-Key on retry.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { CleanupPanel } from "./CleanupPanel";

// The region selection has its own tests (FN-UIX-05); here it hands over a selection.
vi.mock("../uix/RegionSelection", () => ({
  RegionSelection: ({ sha, onChange }: { sha: string; onChange: (ids: number[]) => void }) => (
    <button
      type="button"
      data-testid="region-selection"
      data-sha={sha}
      onClick={() => onChange([7, 3, 7])}
    />
  ),
}));

const SCAN = "00000000-0000-4000-8000-0000000000a1";
const JOB = "00000000-0000-4000-8000-0000000000b1";
const MM = "a".repeat(64);
const PREP = "b".repeat(64);

function op(seq: number, extra: object = {}) {
  return {
    seq,
    type: "cleanup.remove_faces",
    op_version: 1,
    params: { face_ids: [1, 2, 3] },
    enabled: true,
    undone: false,
    status: "ok",
    reason_code: null,
    report: null,
    created_by: "00000000-0000-4000-8000-000000000001",
    created_at: "2026-12-17T08:00:00Z",
    ...extra,
  };
}

function view(extra: object = {}) {
  return {
    scan_id: SCAN,
    case_id: "J-0000006C",
    scan_mm_sha: MM,
    prepared_sha: PREP,
    replay: "done",
    job_id: JOB,
    reason_code: null,
    ops: [op(1)],
    ...extra,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, detail: string) {
  return json(
    {
      error: code,
      http_status: 409,
      message_ru: `msg ${code}`,
      step: "CURRENT",
      gates: [{ code, detail, message_ru: `gate ${detail}`, step: "CURRENT" }],
      correlation_id: "c",
    },
    409,
  );
}

type Sent = { method: string; path: string; key: string | null; body: unknown };
type Reply = () => Response | Promise<Response>;

function setup(gets: object[], writes: Reply[] = [], jobStatus = "queued") {
  const sent: Sent[] = [];
  let g = 0;
  let w = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path.startsWith("/api/v1/jobs/")) {
        return json({
          job_id: JOB,
          type: "scan.cleanup.v1",
          status: jobStatus,
          attempts: 1,
          progress: null,
          result: null,
          error_code: null,
          message_ru: null,
          step: null,
          correlation_id: "c",
          created_at: "2026-12-17T08:00:00Z",
          finished_at: null,
        });
      }
      if (request.method === "GET") return json(gets[Math.min(g++, gets.length - 1)]);
      const text = await request.clone().text();
      sent.push({
        method: request.method,
        path,
        key: request.headers.get("Idempotency-Key"),
        body: text ? JSON.parse(text) : null,
      });
      return writes[Math.min(w++, writes.length - 1)]!();
    }),
  );
  render(<CleanupPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return { sent, user: userEvent.setup() };
}

const removeButton = () =>
  screen.getByRole("button", { name: new RegExp(t("scn.cleanup.remove")) }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("cleanup panel", () => {
  it("waits for the scan in mm", async () => {
    setup([view({ scan_mm_sha: null, prepared_sha: null, ops: [], job_id: null, replay: "none" })]);
    expect(await screen.findByText(t("scn.cleanup.noMm"))).toBeTruthy();
    expect(screen.queryByRole("button", { name: t("scn.cleanup.undo") })).toBeNull();
  });

  it("lists the ops as recorded and the current prepared scan", async () => {
    setup([
      view({
        ops: [
          op(1),
          op(2, { enabled: false, status: "skipped" }),
          op(3, { status: "rejected", reason_code: "PARAM_INVALID" }),
          op(4, { undone: true, status: "skipped" }),
        ],
        replay: "rejected",
        reason_code: "PARAM_INVALID",
      }),
    ]);
    await screen.findByText(t("scn.cleanup.title"));
    const row = (seq: number) =>
      within(document.querySelector(`[data-seq="${seq}"]`) as HTMLElement);
    expect(row(1).getByText(t("scn.cleanup.type.remove_faces"))).toBeTruthy();
    expect(row(1).getByText(`${t("scn.cleanup.faces")} 3`)).toBeTruthy();
    expect(row(1).getByText(t("scn.cleanup.status.ok"))).toBeTruthy();
    expect((row(2).getByRole("checkbox") as HTMLInputElement).checked).toBe(false);
    expect(row(3).getByText("PARAM_INVALID")).toBeTruthy();
    expect(row(4).getByText(t("scn.cleanup.undone"))).toBeTruthy();
    expect((row(4).getByRole("checkbox") as HTMLInputElement).disabled).toBe(true);
    expect(
      screen.getByText(t("scn.cleanup.currentIsPrepared"), { exact: false }).textContent,
    ).toContain(PREP);
    expect(screen.getByText(t("scn.cleanup.replayRejected"), { exact: false })).toBeTruthy();
    expect(screen.getByTestId("region-selection").getAttribute("data-sha")).toBe(PREP);
  });

  it("shows when the prepared scan is the scan in mm (every op disabled)", async () => {
    setup([view({ prepared_sha: MM, ops: [op(1, { enabled: false, status: "skipped" })] })]);
    const line = await screen.findByText(t("scn.cleanup.currentIsMm"), { exact: false });
    expect(line.textContent).toContain(MM);
    expect(screen.getByTestId("region-selection").getAttribute("data-sha")).toBe(MM);
  });

  it("selects on the scan in mm before any op", async () => {
    setup([view({ prepared_sha: null, ops: [], replay: "none", job_id: null })]);
    expect((await screen.findByTestId("region-selection")).getAttribute("data-sha")).toBe(MM);
    expect(screen.getByText(t("scn.cleanup.none"))).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: t("scn.cleanup.undo") }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("removes the selected faces as an op, ids ascending and distinct", async () => {
    const after = view({
      replay: "pending",
      ops: [op(1), op(2, { status: "pending", params: { face_ids: [3, 7] } })],
    });
    const { sent, user } = setup([view()], [() => json(after, 202)]);
    await screen.findByText(t("scn.cleanup.title"));
    expect(removeButton().disabled).toBe(true); // nothing selected
    await user.click(screen.getByTestId("region-selection"));
    expect(removeButton().textContent).toContain("2");
    await user.click(removeButton());
    expect(sent).toEqual([
      {
        method: "POST",
        path: `/api/v1/scans/${SCAN}/cleanup-ops`,
        key: expect.stringMatching(/.+/),
        body: { type: "cleanup.remove_faces", params: { face_ids: [3, 7] } },
      },
    ]);
    expect(await screen.findByText(t("scn.cleanup.status.pending"))).toBeTruthy();
    expect(removeButton().disabled).toBe(true); // the selection is cleared and the replay runs
  });

  it("clears the selection after a change: the mesh it named is replaced", async () => {
    const { user } = setup([view()], [() => json(view({ ops: [op(1), op(2)] }), 202)]);
    await screen.findByText(t("scn.cleanup.title"));
    await user.click(screen.getByTestId("region-selection"));
    await user.click(removeButton());
    await screen.findByText("2", { selector: "td" });
    expect(removeButton().textContent).toContain("0");
    expect(removeButton().disabled).toBe(true);
  });

  it("removes nothing while a replay is running", async () => {
    const { sent, user } = setup([view({ replay: "pending" })]);
    await screen.findByText(t("scn.cleanup.title"));
    await user.click(screen.getByTestId("region-selection"));
    expect(removeButton().textContent).toContain("2");
    expect(removeButton().disabled).toBe(true);
    expect(sent).toHaveLength(0);
  });

  it("disables and enables ops; refusals shown, the key kept for the same change", async () => {
    const off = view({
      prepared_sha: MM,
      replay: "pending",
      ops: [op(1, { enabled: false, status: "pending" })],
    });
    const { sent, user } = setup(
      [view({ ops: [op(1), op(2)] })],
      [
        () => refusal("ILLEGAL_STATE", "op 2 names ids of its input"),
        () => Promise.reject(new TypeError("network")),
        () => json(off, 202),
      ],
    );
    await screen.findByText(t("scn.cleanup.title"));
    const box = () => screen.getByLabelText(`${t("scn.cleanup.enabled")} 1`) as HTMLInputElement;
    await user.click(box());
    expect(await screen.findByText("gate op 2 names ids of its input")).toBeTruthy();
    expect(box().checked).toBe(true); // nothing changed
    await user.click(box());
    expect(await screen.findByText(t("scn.cleanup.unavailable"))).toBeTruthy();
    await user.click(box());
    await screen.findByText(t("scn.cleanup.currentIsMm"), { exact: false });
    expect(sent.map((s) => [s.method, s.path, s.body])).toEqual([
      ["PATCH", `/api/v1/scans/${SCAN}/cleanup-ops/1`, { enabled: false }],
      ["PATCH", `/api/v1/scans/${SCAN}/cleanup-ops/1`, { enabled: false }],
      ["PATCH", `/api/v1/scans/${SCAN}/cleanup-ops/1`, { enabled: false }],
    ]);
    expect(new Set(sent.map((s) => s.key)).size).toBe(1);
  });

  it("undoes the last op", async () => {
    const after = view({
      prepared_sha: MM,
      replay: "pending",
      ops: [op(1, { undone: true, status: "skipped" })],
    });
    const { sent, user } = setup([view()], [() => json(after, 202)]);
    await user.click(await screen.findByRole("button", { name: t("scn.cleanup.undo") }));
    expect(sent[0]!.path).toBe(`/api/v1/scans/${SCAN}/cleanup-ops/undo`);
    expect(await screen.findByText(t("scn.cleanup.undone"))).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: t("scn.cleanup.undo") }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("follows a running replay and reloads when it ends", async () => {
    const gets: object[] = [view({ replay: "pending" }), view({ prepared_sha: "c".repeat(64) })];
    setup(gets, [], "succeeded");
    const line = await screen.findByText(t("scn.cleanup.currentIsPrepared"), { exact: false });
    expect(await screen.findByText("c".repeat(64))).toBeTruthy();
    expect(line).toBeTruthy();
  });

  it("shows a refusal of the screen and an unreachable server", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => refusal("ROLE_FORBIDDEN", "x")),
    );
    render(<CleanupPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
    expect(await screen.findByText("msg ROLE_FORBIDDEN")).toBeTruthy();
    cleanup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Promise.reject(new TypeError("network"))),
    );
    render(<CleanupPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
    expect(await screen.findByText(t("scn.cleanup.unavailable"))).toBeTruthy();
  });
});
