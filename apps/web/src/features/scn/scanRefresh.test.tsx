// XC-STB-M2-FRONTEND: on the scan page a finished step makes the panels of the later steps load
// again. Here the mm scan's job ends in the unit panel; the server has then queued the integrity
// report, and the integrity panel, which showed "no report" when the page opened, follows it
// without the page being reloaded.
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { IntegrityPanel } from "./IntegrityPanel";
import { ScanRefreshProvider } from "./scanRefresh";
import { UnitPanel } from "./UnitPanel";

const SCAN = "4d1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a33";
const MM_JOB = "6f1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a44";
const REPORT_JOB = "6f1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a55";
const CASE = "J-0000005Q";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function unit(over: Record<string, unknown>) {
  return {
    scan_id: SCAN,
    case_id: CASE,
    status: "parsed",
    import_sha: "b".repeat(64),
    case_confirmed: true,
    candidates: [],
    unit: "cm",
    unit_pending: false,
    unit_confirmed: false,
    unit_confirmed_by: null,
    unit_confirmed_at: null,
    job_id: MM_JOB,
    mm_sha: null,
    ...over,
  };
}

function integrity(state: string, jobId: string | null) {
  return { scan_id: SCAN, case_id: CASE, state, job_id: jobId, report: null, reason_code: null };
}

function job(id: string, type: string, status: string) {
  return {
    job_id: id,
    type,
    status,
    attempts: 1,
    progress: null,
    result: null,
    error_code: null,
    message_ru: null,
    step: null,
    correlation_id: "c",
    created_at: "2026-12-10T09:30:00Z",
    finished_at: status === "succeeded" ? "2026-12-10T09:30:05Z" : null,
  };
}

function setup(withProvider: boolean) {
  let mmDone = false;
  const loads = { unit: 0, integrity: 0 };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") {
        return json({ config_version: 1, display_decimals: {}, time_zone: "UTC" });
      }
      if (path === `/api/v1/jobs/${MM_JOB}`) {
        mmDone = true; // the mm job ends; the server queues the integrity report
        return json(job(MM_JOB, "scan.to_mm.v1", "succeeded"));
      }
      if (path === `/api/v1/jobs/${REPORT_JOB}`) {
        return json(job(REPORT_JOB, "scan.integrity.v1", "running"));
      }
      if (path === `/api/v1/scans/${SCAN}/unit`) {
        loads.unit += 1;
        return json(
          mmDone
            ? unit({ unit_confirmed: true, unit_confirmed_at: "2026-12-10T09:30:05Z" })
            : unit({ unit_pending: true }),
        );
      }
      if (path === `/api/v1/scans/${SCAN}/integrity-report`) {
        loads.integrity += 1;
        return json(mmDone ? integrity("pending", REPORT_JOB) : integrity("none", null));
      }
      throw new Error(`unexpected ${path}`);
    }),
  );
  const client = createJudeClient("http://jude.test");
  const panels = (
    <>
      <UnitPanel client={client} scanId={SCAN} />
      <IntegrityPanel client={client} scanId={SCAN} />
    </>
  );
  render(withProvider ? <ScanRefreshProvider>{panels}</ScanRefreshProvider> : panels);
  return loads;
}

const integritySection = () =>
  document.querySelector('section[aria-labelledby="scan-integrity-title"]');

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("scan page refresh", () => {
  it("a finished mm job makes the integrity panel follow the queued report", async () => {
    const loads = setup(true);
    expect(await screen.findByText(t("scn.integrity.none"))).toBeTruthy();
    await waitFor(() => expect(integritySection()?.getAttribute("data-state")).toBe("pending"));
    expect(loads.integrity).toBe(2);
    expect(screen.queryByText(t("scn.integrity.none"))).toBeNull();
  });

  it("without the provider each panel stays on its own (a panel alone works as before)", async () => {
    const loads = setup(false);
    expect(await screen.findByText(t("scn.integrity.none"))).toBeTruthy();
    await waitFor(() => expect(loads.unit).toBe(2)); // the unit panel reloaded itself
    await new Promise((r) => setTimeout(r, 50));
    expect(loads.integrity).toBe(1); // nobody told the integrity panel
    expect(integritySection()?.getAttribute("data-state")).toBe("none");
  });
});
