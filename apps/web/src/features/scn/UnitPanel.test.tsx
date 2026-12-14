// CT-FN-SCN-04: the technician states the file's length unit. All four candidates are shown
// with the scan's extents, none chosen in advance (IDR-24); the chosen unit is sent once; while
// the mm scan is made, the job's progress is shown, then the confirmed unit.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { UnitPanel } from "./UnitPanel";

const SCAN = "4d1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a33";
const JOB = "6f1c0a52-8d0e-4c1f-9a51-0f6f8f0b1a44";
const SETTINGS = {
  config_version: 2,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 1 },
  time_zone: "Asia/Almaty",
};
const CANDIDATES = [
  { unit: "mm", factor: 1, extents_mm: [15.04, 13.0, 12.0] },
  { unit: "cm", factor: 10, extents_mm: [150.4, 130.0, 120.0] },
  { unit: "m", factor: 1000, extents_mm: [15040.0, 13000.0, 12000.0] },
  { unit: "inch", factor: 25.4, extents_mm: [382.016, 330.2, 304.8] },
];

function unit(over: Record<string, unknown> = {}) {
  return {
    scan_id: SCAN,
    case_id: "J-0000005Q",
    status: "parsed",
    import_sha: "b".repeat(64),
    case_confirmed: true,
    candidates: CANDIDATES,
    unit: null,
    unit_pending: false,
    unit_confirmed: false,
    unit_confirmed_by: null,
    unit_confirmed_at: null,
    job_id: null,
    mm_sha: null,
    ...over,
  };
}

const PENDING = unit({ unit: "cm", unit_pending: true, job_id: JOB });
const CONFIRMED = unit({
  unit: "cm",
  unit_confirmed: true,
  unit_confirmed_by: "u",
  unit_confirmed_at: "2026-12-10T09:30:00Z",
  job_id: JOB,
  mm_sha: "d".repeat(64),
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function job(status: string) {
  return {
    job_id: JOB,
    type: "scan.to_mm.v1",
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

type Post = { body: unknown; key: string | null };

function setup(
  gets: unknown[],
  posts: Array<() => Response | Promise<Response>> = [],
  jobs: unknown[] = [],
) {
  const sent: Post[] = [];
  let g = 0;
  let p = 0;
  let j = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/display-settings") return json(SETTINGS);
      if (path === `/api/v1/jobs/${JOB}`) return json(jobs[Math.min(j++, jobs.length - 1)]);
      if (request.method === "POST") {
        expect(path).toBe(`/api/v1/scans/${SCAN}/confirm-unit`);
        sent.push({
          body: await request.clone().json(),
          key: request.headers.get("Idempotency-Key"),
        });
        return posts[Math.min(p++, posts.length - 1)]!();
      }
      expect(path).toBe(`/api/v1/scans/${SCAN}/unit`);
      return json(gets[Math.min(g++, gets.length - 1)]);
    }),
  );
  render(<UnitPanel client={createJudeClient("http://jude.test")} scanId={SCAN} />);
  return { sent, user: userEvent.setup() };
}

const button = () =>
  screen.getByRole("button", { name: t("scn.unit.submit") }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("length unit", () => {
  it("shows all four candidates with their extents, none chosen in advance", async () => {
    setup([unit()]);
    const radios = (await screen.findAllByRole("radio")) as HTMLInputElement[];
    expect(radios.map((r) => r.value)).toEqual(["mm", "cm", "m", "inch"]);
    expect(radios.every((r) => !r.checked)).toBe(true);
    expect(button().disabled).toBe(true);
    const cm = document.querySelector('[data-candidate="cm"]') as HTMLElement;
    expect(await within(cm).findByText("150.4")).toBeTruthy(); // display precision: 1 place
    expect(within(cm).getByText("130.0")).toBeTruthy();
  });

  it("sends the chosen unit once, follows the mm job, then shows the confirmed unit", async () => {
    const { sent, user } = setup(
      [unit(), CONFIRMED],
      [() => json(PENDING, 202)],
      [job("running"), job("succeeded")],
    );
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("scn.unit.cm")));
    await user.click(button());
    expect(await screen.findByText(t("scn.unit.pending"), { exact: false })).toBeTruthy();
    const done = await screen.findByText(
      t("scn.unit.confirmed"),
      { exact: false },
      { timeout: 5000 },
    );
    expect(done.getAttribute("data-unit")).toBe("cm");
    expect(sent).toEqual([{ body: { unit: "cm" }, key: expect.stringMatching(/^[0-9a-f-]{36}$/) }]);
  });

  it("another unit chosen after a failed send is a new statement", async () => {
    const { sent, user } = setup(
      [unit()],
      [() => Promise.reject(new TypeError("offline")), () => json(PENDING, 202)],
      [job("running")],
    );
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("scn.unit.mm")));
    await user.click(button());
    expect(await screen.findByText(t("scn.unit.unavailableSubmit"))).toBeTruthy();
    await user.click(button()); // the same unit again: the same key
    await screen.findByText(t("scn.unit.pending"), { exact: false });
    expect(sent[1]!.key).toBe(sent[0]!.key);
    cleanup();
    const second = setup(
      [unit()],
      [() => Promise.reject(new TypeError("offline")), () => json(PENDING, 202)],
      [job("running")],
    );
    await screen.findAllByRole("radio");
    await second.user.click(screen.getByLabelText(t("scn.unit.mm")));
    await second.user.click(button());
    await screen.findByText(t("scn.unit.unavailableSubmit"));
    await second.user.click(screen.getByLabelText(t("scn.unit.cm")));
    await second.user.click(button());
    await screen.findByText(t("scn.unit.pending"), { exact: false });
    expect(second.sent.map((s) => s.body)).toEqual([{ unit: "mm" }, { unit: "cm" }]);
    expect(second.sent[1]!.key).not.toBe(second.sent[0]!.key);
  });

  it("asks for the case confirmation first", async () => {
    setup([unit({ case_confirmed: false })]);
    expect(await screen.findByText(t("scn.unit.caseFirst"))).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("shows a confirmed unit with its time and offers no choice", async () => {
    setup([CONFIRMED]);
    expect(await screen.findByText("2026-12-10 14:30 (UTC+05:00)")).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("shows the API's refusal", async () => {
    const refusal = {
      error: "ILLEGAL_STATE",
      http_status: 409,
      message_ru: "Единица уже подтверждена.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { user } = setup([unit()], [() => json(refusal, 409)]);
    await screen.findAllByRole("radio");
    await user.click(screen.getByLabelText(t("scn.unit.inch")));
    await user.click(button());
    expect(await screen.findByText("Единица уже подтверждена.")).toBeTruthy();
  });
});
