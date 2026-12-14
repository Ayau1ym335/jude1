// CT-FN-CAS-02: find a case and see everything linked to it. For a case with N objects the
// contents view shows exactly N rows, each with type, version, creator and time.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { CaseContentsPanel } from "./CaseContentsPanel";
import { CaseList } from "./CaseList";

const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function serve(routes: Record<string, (url: URL) => Response | Promise<Response>>) {
  const seen: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      seen.push(url);
      if (url.pathname === "/api/v1/display-settings") return json(SETTINGS);
      const route = routes[url.pathname];
      if (!route) throw new Error(`unexpected ${url.pathname}`);
      return route(url);
    }),
  );
  return seen;
}

const client = () => createJudeClient("http://jude.test");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ROWS = [
  {
    case_id: "J-0000005Q",
    clinic_ref: "A-17/2026",
    status: "active",
    created_at: "2026-12-10T08:00:00Z",
    archived_at: null,
  },
  {
    case_id: "J-0000005R",
    clinic_ref: null,
    status: "archived",
    created_at: "2026-12-09T08:00:00Z",
    archived_at: "2026-12-10T09:00:00Z",
  },
];

describe("case list", () => {
  it("lists cases with links, status and time in the clinic zone", async () => {
    serve({ "/api/v1/cases": () => json(ROWS) });
    render(<CaseList client={client()} />);
    const link = await screen.findByRole("link", { name: "J-0000005Q" });
    expect(link.getAttribute("href")).toBe("/cases/J-0000005Q/case");
    const row = link.closest("tr")!;
    expect(within(row).getByText("A-17/2026")).toBeTruthy();
    expect(within(row).getByText(t("cas.status.active"))).toBeTruthy();
    expect(await within(row).findByText("2026-12-10 13:00 (UTC+05:00)")).toBeTruthy();
    expect(screen.getByText(t("cas.status.archived"))).toBeTruthy();
  });

  it("searches by prefix and includes archived cases only on request", async () => {
    const seen = serve({ "/api/v1/cases": () => json([]) });
    const user = userEvent.setup();
    render(<CaseList client={client()} />);
    expect(await screen.findByText(t("cas.list.none"))).toBeTruthy();
    expect(seen.at(-1)!.searchParams.get("include_archived")).toBe("false");
    expect(seen.at(-1)!.searchParams.has("q")).toBe(false);
    await user.type(screen.getByLabelText(t("cas.list.search")), " A-17 ");
    await user.click(screen.getByRole("button", { name: t("cas.list.find") }));
    await vi.waitFor(() => expect(seen.at(-1)!.searchParams.get("q")).toBe("A-17"));
    await user.click(screen.getByLabelText(t("cas.list.includeArchived")));
    await vi.waitFor(() => expect(seen.at(-1)!.searchParams.get("include_archived")).toBe("true"));
    expect(seen.at(-1)!.searchParams.get("q")).toBe("A-17");
  });

  it("refuses a search over 64 characters before asking", async () => {
    const seen = serve({ "/api/v1/cases": () => json([]) });
    const user = userEvent.setup();
    render(<CaseList client={client()} />);
    await screen.findByText(t("cas.list.none"));
    const before = seen.filter((u) => u.pathname === "/api/v1/cases").length;
    await user.type(screen.getByLabelText(t("cas.list.search")), "x".repeat(65));
    expect(screen.getByText(t("cas.list.searchTooLong"))).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: t("cas.list.find") }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(seen.filter((u) => u.pathname === "/api/v1/cases").length).toBe(before);
  });

  it("says when the server cannot be reached", async () => {
    serve({ "/api/v1/cases": () => Promise.reject(new TypeError("offline")) });
    render(<CaseList client={client()} />);
    expect(await screen.findByText(t("cas.list.unavailable"))).toBeTruthy();
  });
});

const HEADER = {
  case_id: "J-0000005Q",
  clinic_ref: "A-17/2026",
  status: "active",
  created_by: "00000000-0000-4000-8000-000000000001",
  created_by_name: "Админ клиники",
  created_at: "2026-12-10T08:00:00Z",
  archived_at: null,
  consent_references: 2,
  real_patient_data_enabled: "NOT_SET",
  config_version: 2,
};

function object(type: string, id: string, version = 1, name: string | null = "Техник 1") {
  return {
    type,
    id,
    version,
    created_by: "00000000-0000-4000-8000-000000000002",
    created_by_name: name,
    created_at: "2026-12-10T09:30:00Z",
    sha256: null,
  };
}

describe("case contents", () => {
  it("shows exactly N rows with type, version, creator and time", async () => {
    const objects = [
      object("scan", "s1"),
      object("prescription", "p1"),
      object("landmark_set", "l1", 2),
      object("frame", "f1"),
      object("measurement_set", "m1"),
      object("design_version", "d1", 3, null),
      object("approval", "a1"),
      object("export", "e1"),
    ];
    serve({ "/api/v1/cases/J-0000005Q/contents": () => json({ case: HEADER, objects }) });
    render(<CaseContentsPanel client={client()} caseId="J-0000005Q" />);
    await screen.findByText(t("cas.contents.type.scan"));
    const rows = screen.getAllByRole("row").slice(1); // without the header row
    expect(rows).toHaveLength(objects.length);
    for (const [i, row] of rows.entries()) {
      const cells = within(row).getAllByRole("cell");
      expect(cells).toHaveLength(5); // the four FS fields, then the original's SHA-256
      expect(cells.slice(0, 4).every((c) => c.textContent !== "")).toBe(true);
      expect(row.getAttribute("data-type")).toBe(objects[i]!.type);
    }
    const design = rows[5]!;
    expect(within(design).getByText("3")).toBeTruthy();
    expect(within(design).getByText(objects[5]!.created_by)).toBeTruthy(); // no display name
    expect(await within(rows[0]!).findByText("2026-12-10 14:30 (UTC+05:00)")).toBeTruthy();
  });

  it("shows the consent status and the real-data gate on the header", async () => {
    serve({ "/api/v1/cases/J-0000005Q/contents": () => json({ case: HEADER, objects: [] }) });
    render(<CaseContentsPanel client={client()} caseId="J-0000005Q" />);
    expect(await screen.findByText(t("cas.contents.empty"))).toBeTruthy();
    expect(screen.getByText(`${t("cas.contents.consentVersions")} 2`)).toBeTruthy();
    expect(screen.getByText(t("cas.contents.realData.notSet"))).toBeTruthy();
    cleanup();
    serve({
      "/api/v1/cases/J-0000005Q/contents": () =>
        json({
          case: { ...HEADER, consent_references: 0, real_patient_data_enabled: false },
          objects: [],
        }),
    });
    render(<CaseContentsPanel client={client()} caseId="J-0000005Q" />);
    expect(await screen.findByText(t("cas.contents.consentNone"))).toBeTruthy();
    expect(screen.getByText(t("cas.contents.realData.disabled"))).toBeTruthy();
  });

  it("shows the API's refusal for an unknown case", async () => {
    const refusal = {
      error: "NOT_FOUND",
      http_status: 404,
      message_ru: "Случай не найден.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    serve({ "/api/v1/cases/J-0000009Z/contents": () => json(refusal, 404) });
    render(<CaseContentsPanel client={client()} caseId="J-0000009Z" />);
    expect(await screen.findByText("Случай не найден.")).toBeTruthy();
  });
});
