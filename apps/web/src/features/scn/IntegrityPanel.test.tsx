// CT-FN-SCN-05: every metric of the report is shown as measured (zeros as 0, lengths at the
// configured precision), with the kernel version; a missing value is shown as missing, never as
// 0; a report that could not be made shows its reason and no values; a pending report follows
// its job and reloads. The panel states geometry facts only.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { IntegrityPanel } from "./IntegrityPanel";

const SCAN = "00000000-0000-4000-8000-0000000000a1";
const JOB = "00000000-0000-4000-8000-0000000000b1";
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
// synthetic values in the shape of a VER-08 defect phantom's report (not a real scan)
const REPORT = {
  triangles: 1200,
  vertices: 602,
  components: 2,
  boundary_loops: 3,
  longest_loop_mm: 41.26,
  non_manifold_edges: 4,
  non_manifold_vertices: 1,
  isolated_vertices: 5,
  degenerate_faces: 6,
  inconsistent_edges: 7,
  self_intersecting_pairs: 0,
  euler_characteristic: -1,
  watertight: false,
  orientation_consistent: true,
  bbox_mm: [190.04, 152.55, 120],
  kernel_version: "kernel-1.4.0",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function view(state: string, extra: object = {}) {
  return {
    scan_id: SCAN,
    case_id: "J-0000005Q",
    state,
    job_id: null,
    report: null,
    reason_code: null,
    ...extra,
  };
}

function setup(views: object[], job: object = { status: "succeeded" }) {
  let n = 0;
  const gets: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      gets.push(path);
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      if (path.startsWith("/api/v1/jobs/")) {
        return json({
          job_id: JOB,
          type: "scan.integrity.v1",
          status: "queued",
          attempts: 1,
          progress: null,
          result: null,
          error_code: null,
          message_ru: null,
          step: null,
          correlation_id: "c",
          created_at: "2026-12-17T08:00:00Z",
          finished_at: null,
          ...job,
        });
      }
      expect(path).toBe(`/api/v1/scans/${SCAN}/integrity-report`);
      return json(views[Math.min(n++, views.length - 1)]);
    }),
  );
  render(<IntegrityPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return gets;
}

const cell = (metric: string) =>
  within(document.querySelector(`[data-metric="${metric}"]`) as HTMLElement).getByRole("cell");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("integrity report panel", () => {
  it("shows every metric as measured, zeros as 0, lengths at the configured precision", async () => {
    setup([view("reported", { job_id: JOB, report: REPORT })]);
    await screen.findByText(t("scn.integrity.geometryOnly"));
    const counts: Record<string, string> = {
      triangles: "1200",
      vertices: "602",
      components: "2",
      boundary_loops: "3",
      non_manifold_edges: "4",
      non_manifold_vertices: "1",
      isolated_vertices: "5",
      degenerate_faces: "6",
      inconsistent_edges: "7",
      self_intersecting_pairs: "0",
      euler_characteristic: "-1",
    };
    for (const [metric, value] of Object.entries(counts))
      expect(cell(metric).textContent).toBe(value);
    expect(cell("watertight").textContent).toBe(t("scn.integrity.no"));
    expect(cell("orientation_consistent").textContent).toBe(t("scn.integrity.yes"));
    expect(await within(cell("longest_loop_mm")).findByText("41.3")).toBeTruthy();
    expect(cell("bbox_mm").textContent).toBe("190.0 × 152.6 × 120.0");
    expect(cell("kernel_version").textContent).toBe("kernel-1.4.0");
    expect(
      within(document.querySelector('[data-metric="triangles"]') as HTMLElement).getByRole(
        "rowheader",
      ).textContent,
    ).toBe(t("scn.integrity.metric.triangles"));
  });

  it("shows a missing value as missing, never as 0", async () => {
    const partial = { ...REPORT } as Record<string, unknown>;
    delete partial.degenerate_faces;
    delete partial.watertight;
    delete partial.longest_loop_mm;
    delete partial.bbox_mm;
    setup([view("reported", { report: partial })]);
    await screen.findByText(t("scn.integrity.geometryOnly"));
    for (const metric of ["degenerate_faces", "watertight", "longest_loop_mm", "bbox_mm"]) {
      expect(cell(metric).textContent).toBe(t("scn.integrity.absent"));
    }
  });

  it("a report that could not be made shows its reason and no values", async () => {
    setup([view("failed", { job_id: JOB, reason_code: "SELF_INTERSECTION_TIMEOUT" })]);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(t("scn.integrity.failed"));
    expect(alert.textContent).toContain(t("scn.integrity.reason.SELF_INTERSECTION_TIMEOUT"));
    expect(alert.textContent).toContain("SELF_INTERSECTION_TIMEOUT");
    expect(screen.queryByRole("table")).toBeNull();
    cleanup();
    setup([view("failed", { reason_code: "KERNEL_FAILURE" })]);
    const other = await screen.findByRole("alert");
    expect(other.textContent).toContain(t("scn.integrity.reason.other"));
    expect(other.textContent).toContain("KERNEL_FAILURE");
    cleanup();
    setup([view("failed", { reason_code: "PARAM_NOT_SET" })]);
    expect((await screen.findByRole("alert")).textContent).toContain(
      t("scn.integrity.reason.PARAM_NOT_SET"),
    );
  });

  it("follows a pending report's job and then shows the report", async () => {
    const gets = setup([
      view("pending", { job_id: JOB }),
      view("reported", { job_id: JOB, report: REPORT }),
    ]);
    expect(await screen.findByText(t("scn.integrity.geometryOnly"))).toBeTruthy();
    expect(gets).toContain(`/api/v1/jobs/${JOB}`);
    expect(gets.filter((g) => g.endsWith("/integrity-report"))).toHaveLength(2);
  });

  it("says when the scan is not in mm yet", async () => {
    setup([view("none")]);
    expect(await screen.findByText(t("scn.integrity.none"))).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("shows a refusal and an unreachable server", async () => {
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
    render(<IntegrityPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
    expect(await screen.findByText("Недостаточно прав.")).toBeTruthy();
    cleanup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Promise.reject(new TypeError("network"))),
    );
    render(<IntegrityPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
    expect(await screen.findByText(t("scn.integrity.unavailable"))).toBeTruthy();
  });
});
