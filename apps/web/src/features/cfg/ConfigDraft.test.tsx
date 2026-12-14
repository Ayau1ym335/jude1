// CT-FN-CFG-01: the technician enters clinic-owned values; nothing is proposed. A new
// installation's draft shows every section NOT_SET; a section is sent only when complete, with
// If-Match on the draft's revision and an Idempotency-Key kept across retries; the server's
// verdict (CONFIG_SCHEMA pointers, VERSION_CONFLICT) is shown on the fields and the section.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import served from "../../../../../packages/contracts/fixtures/config_schema.json";
import { t } from "../../i18n";
import { ConfigDraft } from "./ConfigDraft";
import { sectionLabel } from "./labels";

const NAMES = Object.keys(served.properties.sections.properties);

function draft(revision: number, sections: Record<string, unknown> = {}, extra: object = {}) {
  return {
    id: "d1",
    base_version: null,
    revision,
    document: {
      schema: "config/1",
      test_only: false,
      sections: { ...Object.fromEntries(NAMES.map((n) => [n, "NOT_SET"])), ...sections },
    },
    changed_sections: Object.keys(sections),
    ...extra,
  };
}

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

type Sent = {
  method: string;
  path: string;
  key: string | null;
  ifMatch: string | null;
  body: unknown;
};
type Reply = () => Response | Promise<Response>;

function setup(drafts: Reply[], writes: Reply[] = []) {
  const sent: Sent[] = [];
  let d = 0;
  let w = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/config/schema") return json(served);
      if (request.method === "GET") {
        expect(path).toBe("/api/v1/config/draft");
        return drafts[Math.min(d++, drafts.length - 1)]!();
      }
      sent.push({
        method: request.method,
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

const section = (name: string) => screen.getByRole("region", { name: sectionLabel(name) });
const inSection = (name: string) => within(section(name));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("configuration draft", () => {
  it("opens a draft when none is open (not test-only unless chosen), key kept on retry", async () => {
    const { sent, user } = setup(
      [() => refusal("NOT_FOUND", 404)],
      [() => Promise.reject(new TypeError("network")), () => json(draft(1), 201)],
    );
    await screen.findByText(t("cfg.noDraft"));
    expect((screen.getByLabelText(t("cfg.testOnly.label")) as HTMLInputElement).checked).toBe(
      false,
    );
    await user.click(screen.getByRole("button", { name: t("cfg.open") }));
    expect(await screen.findByText(t("cfg.unavailable"))).toBeTruthy();
    await user.click(screen.getByRole("button", { name: t("cfg.open") }));
    expect(await screen.findByText(`${t("cfg.notSetCount")} 19 / 19`)).toBeTruthy();
    expect(sent.map((s) => [s.path, s.body])).toEqual([
      ["/api/v1/config/draft", { test_only: false }],
      ["/api/v1/config/draft", { test_only: false }],
    ]);
    expect(sent[0]!.key).toBe(sent[1]!.key);
  });

  it("a changed choice is a new request; the production refusal is shown", async () => {
    const { sent, user } = setup(
      [() => refusal("NOT_FOUND", 404)],
      [() => refusal("TEST_ONLY_VALUE", 422, ["/test_only"]), () => json(draft(1), 201)],
    );
    await screen.findByText(t("cfg.noDraft"));
    await user.click(screen.getByLabelText(t("cfg.testOnly.label")));
    await user.click(screen.getByRole("button", { name: t("cfg.open") }));
    expect(await screen.findByText("msg TEST_ONLY_VALUE")).toBeTruthy();
    await user.click(screen.getByLabelText(t("cfg.testOnly.label")));
    await user.click(screen.getByRole("button", { name: t("cfg.open") }));
    await screen.findByText(t("cfg.base.none"));
    expect(sent.map((s) => s.body)).toEqual([{ test_only: true }, { test_only: false }]);
    expect(sent[0]!.key).not.toBe(sent[1]!.key);
  });

  it("shows every section NOT_SET with nothing proposed; the real-data gate is one panel", async () => {
    const { user } = setup([() => json(draft(1))]);
    await screen.findByText(`${t("cfg.notSetCount")} 19 / 19`);
    const generic = NAMES.filter(
      (n) => n !== "real_patient_data_enabled" && n !== "privacy_records",
    );
    for (const name of generic)
      expect(inSection(name).getByText(t("cfg.state.notSet"))).toBeTruthy();
    expect(screen.queryByRole("region", { name: sectionLabel("privacy_records") })).toBeNull();
    expect(
      inSection("real_patient_data_enabled").getByText(
        `${t("cfg.realData.inDraft")} ${t("cfg.realData.notSet")}`,
      ),
    ).toBeTruthy();
    await user.click(
      inSection("second_person_config_approval").getByRole("button", { name: t("cfg.fill") }),
    );
    const radios = inSection("second_person_config_approval").getAllByRole(
      "radio",
    ) as HTMLInputElement[];
    expect(radios.map((r) => r.checked)).toEqual([false, false]); // no answer chosen
    await user.click(inSection("quality_gate").getByRole("button", { name: t("cfg.fill") }));
    const choices = inSection("quality_gate").getAllByRole("combobox") as HTMLSelectElement[];
    expect(choices.map((c) => c.value)).toEqual(["", ""]); // metric and action: none chosen
    const inputs = inSection("quality_gate").getAllByRole("textbox") as HTMLInputElement[];
    expect(inputs.every((i) => i.value === "")).toBe(true);
  });

  it("sends a complete section with If-Match and shows the new revision", async () => {
    const saved = draft(2, { time_zone: "Asia/Almaty" });
    const { sent, user } = setup([() => json(draft(1))], [() => json(saved)]);
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(inSection("time_zone").getByRole("button", { name: t("cfg.fill") }));
    await user.click(inSection("time_zone").getByRole("button", { name: t("cfg.save") }));
    expect(inSection("time_zone").getByRole("alert").textContent).toContain(
      t("cfg.problem.missing"),
    );
    expect(sent).toHaveLength(0); // incomplete: nothing sent
    await user.type(inSection("time_zone").getByRole("textbox"), "Asia/Almaty");
    await user.click(inSection("time_zone").getByRole("button", { name: t("cfg.save") }));
    expect(await screen.findByText(`${t("cfg.revision")} 2`)).toBeTruthy();
    expect(sent).toEqual([
      {
        method: "PUT",
        path: "/api/v1/config/draft/sections/time_zone",
        key: expect.stringMatching(/.+/),
        ifMatch: '"1"',
        body: { value: "Asia/Almaty" },
      },
    ]);
    expect(section("time_zone").getAttribute("data-set")).toBe("true");
    expect(inSection("time_zone").getByText(t("cfg.state.changed"), { exact: false })).toBeTruthy();
    expect(screen.getByText(`${t("cfg.notSetCount")} 18 / 19`)).toBeTruthy();
  });

  it("sends numbers as numbers and refuses a fraction where an integer is needed", async () => {
    const { sent, user } = setup(
      [() => json(draft(1))],
      [() => json(draft(2, { display_decimals: { length_mm: 1, angle_deg: 0, percent: 2 } }))],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(inSection("display_decimals").getByRole("button", { name: t("cfg.fill") }));
    const [len, ang, pct] = inSection("display_decimals").getAllByRole("textbox");
    await user.type(len!, "1.5");
    await user.type(ang!, "0");
    await user.type(pct!, "2");
    await user.click(inSection("display_decimals").getByRole("button", { name: t("cfg.save") }));
    expect(inSection("display_decimals").getByRole("alert").textContent).toContain(
      t("cfg.problem.integer"),
    );
    expect(len!.getAttribute("aria-invalid")).toBe("true");
    expect(sent).toHaveLength(0);
    await user.clear(len!);
    await user.type(len!, "1");
    await user.click(inSection("display_decimals").getByRole("button", { name: t("cfg.save") }));
    await screen.findByText(`${t("cfg.revision")} 2`);
    expect(sent[0]!.body).toEqual({ value: { length_mm: 1, angle_deg: 0, percent: 2 } });
  });

  it("edits a stored value from what is stored and can make a section NOT_SET again", async () => {
    const stored = { min: [1, 2, 3], max: [4, 5, 6] };
    const { sent, user } = setup(
      [() => json(draft(3, { plausible_bbox_mm: stored }))],
      [
        () => json(draft(4, { plausible_bbox_mm: { ...stored, max: [4, 5, 7] } })),
        () => json(draft(5)),
      ],
    );
    await screen.findByText(`${t("cfg.revision")} 3`);
    await user.click(inSection("plausible_bbox_mm").getByRole("button", { name: t("cfg.edit") }));
    const boxes = inSection("plausible_bbox_mm").getAllByRole("textbox") as HTMLInputElement[];
    expect(boxes.map((b) => b.value)).toEqual(["1", "2", "3", "4", "5", "6"]);
    await user.clear(boxes[5]!);
    await user.type(boxes[5]!, "7");
    await user.click(inSection("plausible_bbox_mm").getByRole("button", { name: t("cfg.save") }));
    await screen.findByText(`${t("cfg.revision")} 4`);
    await user.click(inSection("plausible_bbox_mm").getByRole("button", { name: t("cfg.unset") }));
    await screen.findByText(`${t("cfg.revision")} 5`);
    expect(sent.map((s) => [s.ifMatch, s.body])).toEqual([
      ['"3"', { value: { min: [1, 2, 3], max: [4, 5, 7] } }],
      ['"4"', { value: "NOT_SET" }],
    ]);
  });

  it("marks the places the server refuses and keeps the key for the same section value", async () => {
    const { sent, user } = setup(
      [() => json(draft(1))],
      [
        () => refusal("CONFIG_SCHEMA", 422, ["/sections/zone_categories/1/code"]),
        () => refusal("CONFIG_SCHEMA", 422, ["/sections/zone_categories/1/code"]),
      ],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    const zones = () => inSection("zone_categories");
    await user.click(zones().getByRole("button", { name: t("cfg.fill") }));
    expect(
      (zones().getByRole("button", { name: t("cfg.removeItem") }) as HTMLButtonElement).disabled,
    ).toBe(true);
    await user.click(zones().getByRole("button", { name: t("cfg.addItem") }));
    const fields = zones().getAllByRole("textbox");
    expect(fields).toHaveLength(4);
    for (const [i, text] of ["a", "Зона А", "a", "Зона Б"].entries())
      await user.type(fields[i]!, text);
    await user.click(zones().getByRole("button", { name: t("cfg.save") }));
    expect(await zones().findByText("msg CONFIG_SCHEMA")).toBeTruthy();
    expect(zones().getAllByRole("textbox")[2]!.getAttribute("aria-invalid")).toBe("true");
    expect(zones().getAllByRole("textbox")[0]!.getAttribute("aria-invalid")).toBe("false");
    expect(zones().getByLabelText(t("cfg.refusedPlaces")).textContent).toContain(
      `${t("cfg.section.zone_categories")} › 2 › ${t("cfg.field.code")}`,
    );
    await user.click(zones().getByRole("button", { name: t("cfg.save") }));
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[0]!.key).toBe(sent[1]!.key);
    expect(sent[0]!.body).toEqual({
      value: [
        { code: "a", name_ru: "Зона А" },
        { code: "a", name_ru: "Зона Б" },
      ],
    });
    await user.click(zones().getAllByRole("button", { name: t("cfg.removeItem") })[1]!);
    expect(zones().getAllByRole("textbox")).toHaveLength(2);
  });

  it("after a conflict reloads the draft and saves the typed value on the new revision", async () => {
    const { sent, user } = setup(
      [() => json(draft(1)), () => json(draft(7, { time_zone: "UTC" }))],
      [() => refusal("VERSION_CONFLICT", 409), () => json(draft(8, { time_zone: "Asia/Almaty" }))],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(inSection("time_zone").getByRole("button", { name: t("cfg.fill") }));
    await user.type(inSection("time_zone").getByRole("textbox"), "Asia/Almaty");
    await user.click(inSection("time_zone").getByRole("button", { name: t("cfg.save") }));
    await user.click(await inSection("time_zone").findByRole("button", { name: t("cfg.reload") }));
    expect(await screen.findByText(`${t("cfg.revision")} 7`)).toBeTruthy();
    expect((inSection("time_zone").getByRole("textbox") as HTMLInputElement).value).toBe(
      "Asia/Almaty",
    );
    await user.click(inSection("time_zone").getByRole("button", { name: t("cfg.save") }));
    await screen.findByText(`${t("cfg.revision")} 8`);
    expect(sent.map((s) => s.ifMatch)).toEqual(['"1"', '"7"']);
  });

  it("shows the base version and the test-only notice", async () => {
    setup([
      () =>
        json(
          draft(
            2,
            {},
            {
              base_version: 4,
              document: {
                schema: "config/1",
                test_only: true,
                sections: draft(1).document.sections,
              },
            },
          ),
        ),
    ]);
    expect(await screen.findByText(`${t("cfg.base.version")} 4`)).toBeTruthy();
    expect(screen.getByText(t("cfg.testOnly.notice"))).toBeTruthy();
  });

  it("shows a refusal of the screen itself", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => refusal("ROLE_FORBIDDEN", 403)),
    );
    render(<ConfigDraft client={createJudeClient("http://jude.test")} />);
    expect(await screen.findByText("msg ROLE_FORBIDDEN")).toBeTruthy();
  });
});
