// CT-FN-SCN-12: download the original scan. The download goes to the server, which sends the
// stored bytes unchanged under a pseudonymous name; the case view shows the SHA-256 of the
// original so the download can be checked.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { CaseContentsPanel } from "../cas/CaseContentsPanel";
import { CaseConfirmationPanel } from "./CaseConfirmationPanel";
import { originalHref } from "./original";

const SCAN = "4d1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a33";
const SHA = "c".repeat(64);
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function serve(routes: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      if (!(path in routes)) throw new Error(`unexpected ${path}`);
      return json(routes[path]);
    }),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("original scan", () => {
  it("links to the server's download, never naming the file itself", async () => {
    expect(originalHref(SCAN)).toBe(`/api/v1/scans/${SCAN}/original`);
    serve({
      [`/api/v1/scans/${SCAN}/case-confirmation`]: {
        scan_id: SCAN,
        case_id: "J-0000005Q",
        clinic_ref: null,
        file_name: "Иванов.stl",
        uploaded_at: "2026-12-10T08:00:00Z",
        status: "parsed",
        import_sha: "b".repeat(64),
        case_confirmed: true,
        case_confirmed_by: "u",
        case_confirmed_at: "2026-12-10T09:00:00Z",
      },
    });
    render(<CaseConfirmationPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
    const link = await screen.findByRole("link", { name: t("scn.original.download") });
    expect(link.getAttribute("href")).toBe(originalHref(SCAN));
    expect(link.hasAttribute("download")).toBe(false);
    expect(link.getAttribute("href")).not.toContain("Иванов");
  });

  it("shows the SHA-256 of the original in the case view, for scans only", async () => {
    const object = (type: string, id: string, sha: string | null) => ({
      type,
      id,
      version: 1,
      created_by: "u",
      created_by_name: "Техник",
      created_at: "2026-12-10T08:00:00Z",
      sha256: sha,
    });
    serve({
      "/api/v1/cases/J-0000005Q/contents": {
        case: {
          case_id: "J-0000005Q",
          clinic_ref: null,
          status: "active",
          created_by: "u",
          created_by_name: null,
          created_at: "2026-12-10T07:00:00Z",
          archived_at: null,
          consent_references: 1,
          real_patient_data_enabled: false,
          config_version: 1,
        },
        objects: [object("scan", SCAN, SHA), object("prescription", "p1", null)],
      },
    });
    render(<CaseContentsPanel client={createJudeClient("http://jude.test")} caseId="J-0000005Q" />);
    const scanLink = await screen.findByRole("link", { name: t("cas.contents.type.scan") });
    expect(scanLink.getAttribute("href")).toBe(`/cases/J-0000005Q/scans/${SCAN}`);
    const scanRow = scanLink.closest("tr")!;
    expect(within(scanRow).getByText(SHA).hasAttribute("data-sha256")).toBe(true);
    const rxRow = screen.getByText(t("cas.contents.type.prescription")).closest("tr")!;
    expect(rxRow.querySelector("[data-sha256]")).toBeNull();
  });
});
