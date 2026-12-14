// CT-FN-CFG-08: the real-patient-data gate in the draft. Nothing is proposed (a new draft holds
// NOT_SET, under which uploads are refused); allowing needs both privacy record IDs and an
// explicit confirmation, and saves the records before the flag, each on the revision the
// previous save returned; disallowing or unsetting saves only the flag. Enabling takes effect
// only through publication (FN-CFG-02), which the server audits and checks again.
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import served from "../../../../../packages/contracts/fixtures/config_schema.json";
import { t } from "../../i18n";
import { ConfigDraft } from "./ConfigDraft";

const NAMES = Object.keys(served.properties.sections.properties);
const RECORDS = { decision_record_id: "DR-TEST-1", ver22_record_id: "VER22-TEST-1" };

function draft(revision: number, sections: Record<string, unknown> = {}) {
  return {
    id: "d1",
    base_version: 2,
    revision,
    document: {
      schema: "config/1",
      test_only: false,
      sections: { ...Object.fromEntries(NAMES.map((n) => [n, "NOT_SET"])), ...sections },
    },
    changed_sections: Object.keys(sections),
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, status: number) {
  return json(
    {
      error: code,
      http_status: status,
      message_ru: `msg ${code}`,
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    },
    status,
  );
}

type Sent = { path: string; key: string | null; ifMatch: string | null; body: unknown };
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
      if (request.method === "GET") return drafts[Math.min(d++, drafts.length - 1)]!();
      sent.push({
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

const gate = () =>
  within(screen.getByRole("region", { name: t("cfg.section.real_patient_data_enabled") }));
const option = (key: "cfg.realData.notSet" | "cfg.realData.disallowed" | "cfg.realData.allowed") =>
  gate().getByLabelText(t(key)) as HTMLInputElement;
const saveButton = () =>
  gate().getByRole("button", { name: t("cfg.realData.save") }) as HTMLButtonElement;
const confirmBox = () => gate().getByLabelText(t("cfg.realData.confirm")) as HTMLInputElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("real-patient-data gate", () => {
  it("starts at what the draft holds and sends nothing unchanged", async () => {
    setup([() => json(draft(1))]);
    await screen.findByText(`${t("cfg.revision")} 1`);
    expect(option("cfg.realData.notSet").checked).toBe(true);
    expect(option("cfg.realData.allowed").checked).toBe(false);
    expect(saveButton().disabled).toBe(true);
    expect(gate().queryByLabelText(t("cfg.field.decision_record_id"))).toBeNull();
  });

  it("allowing needs both records and the confirmation, then saves records before the flag", async () => {
    const withRecords = draft(2, { privacy_records: RECORDS });
    const allowed = draft(3, { privacy_records: RECORDS, real_patient_data_enabled: true });
    const { sent, user } = setup(
      [() => json(draft(1))],
      [() => json(withRecords), () => json(allowed)],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(option("cfg.realData.allowed"));
    const decision = gate().getByLabelText(t("cfg.field.decision_record_id")) as HTMLInputElement;
    const ver22 = gate().getByLabelText(t("cfg.field.ver22_record_id")) as HTMLInputElement;
    expect([decision.value, ver22.value]).toEqual(["", ""]); // nothing proposed
    expect(gate().getByText(t("cfg.realData.recordsRequired"))).toBeTruthy();
    expect(confirmBox().disabled).toBe(true);
    expect(saveButton().disabled).toBe(true);
    await user.type(decision, " DR-TEST-1 ");
    expect(saveButton().disabled).toBe(true); // one record is not enough
    expect(gate().getByText(t("cfg.realData.recordsRequired"))).toBeTruthy();
    expect(confirmBox().disabled).toBe(true);
    await user.type(ver22, "VER22-TEST-1");
    expect(gate().queryByText(t("cfg.realData.recordsRequired"))).toBeNull();
    expect(saveButton().disabled).toBe(true); // not yet confirmed
    await user.click(confirmBox());
    await user.click(saveButton());
    expect(await gate().findByText(t("cfg.realData.saved"))).toBeTruthy();
    expect(sent).toEqual([
      {
        path: "/api/v1/config/draft/sections/privacy_records",
        key: expect.stringMatching(/.+/),
        ifMatch: '"1"',
        body: { value: RECORDS },
      },
      {
        path: "/api/v1/config/draft/sections/real_patient_data_enabled",
        key: expect.stringMatching(/.+/),
        ifMatch: '"2"',
        body: { value: true },
      },
    ]);
    expect(screen.getByText(`${t("cfg.revision")} 3`)).toBeTruthy();
    expect(
      gate().getByText(`${t("cfg.realData.inDraft")} ${t("cfg.realData.allowed")}`, {
        exact: false,
      }),
    ).toBeTruthy();
    expect(confirmBox().checked).toBe(false); // a further change is confirmed again
  });

  it("editing a record after confirming withdraws the confirmation", async () => {
    const { user } = setup([() => json(draft(1))]);
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(option("cfg.realData.allowed"));
    const decision = gate().getByLabelText(t("cfg.field.decision_record_id"));
    await user.type(decision, "A");
    await user.type(gate().getByLabelText(t("cfg.field.ver22_record_id")), "B");
    await user.click(confirmBox());
    expect(saveButton().disabled).toBe(false);
    await user.clear(decision);
    expect(confirmBox().checked).toBe(false);
    expect(saveButton().disabled).toBe(true);
    await user.type(decision, "C");
    expect(saveButton().disabled).toBe(true);
    await user.click(confirmBox());
    await user.type(gate().getByLabelText(t("cfg.field.ver22_record_id")), "D");
    expect(confirmBox().checked).toBe(false);
  });

  it("changing the choice withdraws the confirmation", async () => {
    const { user } = setup([() => json(draft(1))]);
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(option("cfg.realData.allowed"));
    await user.type(gate().getByLabelText(t("cfg.field.decision_record_id")), "A");
    await user.type(gate().getByLabelText(t("cfg.field.ver22_record_id")), "B");
    await user.click(confirmBox());
    await user.click(option("cfg.realData.disallowed"));
    await user.click(option("cfg.realData.allowed"));
    expect(confirmBox().checked).toBe(false);
    expect(saveButton().disabled).toBe(true);
  });

  it("disallowing saves only the flag and keeps the records", async () => {
    const stored = { privacy_records: RECORDS, real_patient_data_enabled: true };
    const { sent, user } = setup(
      [() => json(draft(4, stored))],
      [() => json(draft(5, { ...stored, real_patient_data_enabled: false }))],
    );
    await screen.findByText(`${t("cfg.revision")} 4`);
    expect(option("cfg.realData.allowed").checked).toBe(true);
    expect(
      (gate().getByLabelText(t("cfg.field.decision_record_id")) as HTMLInputElement).value,
    ).toBe("DR-TEST-1");
    await user.click(option("cfg.realData.disallowed"));
    await user.click(saveButton());
    await screen.findByText(`${t("cfg.revision")} 5`);
    expect(sent.map((s) => [s.path, s.ifMatch, s.body])).toEqual([
      ["/api/v1/config/draft/sections/real_patient_data_enabled", '"4"', { value: false }],
    ]);
  });

  it("allowing with the stored records saves only the flag; unsetting sends NOT_SET", async () => {
    const stored = { privacy_records: RECORDS, real_patient_data_enabled: false };
    const { sent, user } = setup(
      [() => json(draft(1, stored))],
      [
        () => json(draft(2, { ...stored, real_patient_data_enabled: true })),
        () => json(draft(3, { ...stored, real_patient_data_enabled: "NOT_SET" })),
      ],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(option("cfg.realData.allowed"));
    await user.click(confirmBox());
    await user.click(saveButton());
    await screen.findByText(`${t("cfg.revision")} 2`);
    await user.click(option("cfg.realData.notSet"));
    await user.click(saveButton());
    await screen.findByText(`${t("cfg.revision")} 3`);
    expect(sent.map((s) => [s.path.split("/").at(-1), s.ifMatch, s.body])).toEqual([
      ["real_patient_data_enabled", '"1"', { value: true }],
      ["real_patient_data_enabled", '"2"', { value: "NOT_SET" }],
    ]);
  });

  it("disallowing without records sends no records", async () => {
    const { sent, user } = setup(
      [() => json(draft(1))],
      [() => json(draft(2, { real_patient_data_enabled: false }))],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(option("cfg.realData.disallowed"));
    await user.click(saveButton());
    await screen.findByText(`${t("cfg.revision")} 2`);
    expect(sent.map((s) => [s.path.split("/").at(-1), s.body])).toEqual([
      ["real_patient_data_enabled", { value: false }],
    ]);
  });

  it("changing a record while allowed saves only the records, confirmed again", async () => {
    const stored = { privacy_records: RECORDS, real_patient_data_enabled: true };
    const changed = { ...RECORDS, ver22_record_id: "VER22-TEST-2" };
    const { sent, user } = setup(
      [() => json(draft(7, stored))],
      [() => json(draft(8, { ...stored, privacy_records: changed }))],
    );
    await screen.findByText(`${t("cfg.revision")} 7`);
    expect(saveButton().disabled).toBe(true);
    const ver22 = gate().getByLabelText(t("cfg.field.ver22_record_id"));
    await user.clear(ver22);
    await user.type(ver22, "VER22-TEST-2");
    expect(saveButton().disabled).toBe(true); // a changed record is confirmed again
    await user.click(confirmBox());
    await user.click(saveButton());
    await screen.findByText(`${t("cfg.revision")} 8`);
    expect(sent.map((s) => [s.path.split("/").at(-1), s.ifMatch, s.body])).toEqual([
      ["privacy_records", '"7"', { value: changed }],
    ]);
  });

  it("when the flag save fails after the records, a retry sends only the flag with its key", async () => {
    const withRecords = draft(2, { privacy_records: RECORDS });
    const { sent, user } = setup(
      [() => json(draft(1)), () => json(withRecords)],
      [
        () => json(withRecords),
        () => Promise.reject(new TypeError("network")),
        () => refusal("VERSION_CONFLICT", 409),
        () => json(draft(6, { privacy_records: RECORDS, real_patient_data_enabled: true })),
      ],
    );
    await screen.findByText(`${t("cfg.revision")} 1`);
    await user.click(option("cfg.realData.allowed"));
    await user.type(
      gate().getByLabelText(t("cfg.field.decision_record_id")),
      RECORDS.decision_record_id,
    );
    await user.type(gate().getByLabelText(t("cfg.field.ver22_record_id")), RECORDS.ver22_record_id);
    await user.click(confirmBox());
    await user.click(saveButton());
    expect(await gate().findByText(t("cfg.unavailable"))).toBeTruthy();
    expect(gate().queryByText(t("cfg.realData.saved"))).toBeNull();
    await user.click(saveButton()); // still confirmed: the flag was not saved
    expect(await gate().findByText("msg VERSION_CONFLICT")).toBeTruthy();
    await user.click(gate().getByRole("button", { name: t("cfg.reload") }));
    await user.click(saveButton());
    expect(await gate().findByText(t("cfg.realData.saved"))).toBeTruthy();
    expect(sent.map((s) => [s.path.split("/").at(-1), s.ifMatch])).toEqual([
      ["privacy_records", '"1"'],
      ["real_patient_data_enabled", '"2"'],
      ["real_patient_data_enabled", '"2"'],
      ["real_patient_data_enabled", '"2"'],
    ]);
    expect(new Set(sent.slice(1).map((s) => s.key)).size).toBe(1);
  });
});
