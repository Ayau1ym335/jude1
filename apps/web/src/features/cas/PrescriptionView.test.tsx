// CT-FN-CAS-07: view or download a prescription file. Each access goes to the server, which logs
// one read event and names the file with the pseudonymous case ID only; the page offers the two
// links and never builds a file name of its own.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { PrescriptionPanel } from "./PrescriptionPanel";
import { fileHref } from "./prescriptions";

const CASE = "J-0000005Q";
const ID = "8f0c0a52-8d0e-4c1f-9a51-0f6f8f0b1a22";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("prescription view and download", () => {
  it("builds the server's view and download addresses", () => {
    expect(fileHref(ID, "inline")).toBe(`/api/v1/prescriptions/${ID}/file?disposition=inline`);
    expect(fileHref(ID, "attachment")).toBe(`/api/v1/prescriptions/${ID}/file`);
    expect(fileHref("a/b", "attachment")).toBe("/api/v1/prescriptions/a%2Fb/file");
  });

  it("offers view and download for each listed file, and no uploaded name in the links", async () => {
    const item = {
      id: ID,
      file_name: "Иванов рецепт.pdf",
      sha256: "a".repeat(64),
      mime: "application/pdf",
      size_bytes: 10,
      label: null,
      attached_by: "00000000-0000-4000-8000-000000000001",
      attached_at: "2026-12-10T08:00:00Z",
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ case_id: CASE, prescriptions: [item] }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
      ),
    );
    render(<PrescriptionPanel client={createJudeClient("http://jude.test")} caseId={CASE} />);
    const row = (await screen.findByText(item.file_name)).closest("li")!;
    const view = within(row).getByRole("link", { name: t("cas.rx.view") });
    const download = within(row).getByRole("link", { name: t("cas.rx.download") });
    expect(view.getAttribute("href")).toBe(fileHref(ID, "inline"));
    expect(view.getAttribute("target")).toBe("_blank");
    expect(view.getAttribute("rel")).toContain("noopener");
    expect(download.getAttribute("href")).toBe(fileHref(ID, "attachment"));
    expect(download.hasAttribute("download")).toBe(false); // the server names the file
    for (const link of [view, download]) expect(link.getAttribute("href")).not.toContain("Иванов");
  });
});
