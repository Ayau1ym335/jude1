// CT-FN-CFG-01 (editor core) over the served config/1 schema: every section opens empty (no
// value is proposed, INV-12), a value round-trips through the editor unchanged, and incomplete
// or non-numeric places are reported by JSON pointer.
import { describe, expect, it } from "vitest";

import served from "../../../../../packages/contracts/fixtures/config_schema.json";
import {
  NOT_SET,
  blank,
  build,
  fixedLength,
  fromValue,
  typedBranch,
  type Edit,
  type Schema,
} from "./schemaForm";

const sections = served.properties.sections.properties as unknown as Record<string, Schema>;
const names = Object.keys(sections);

/** Every leaf of an editor state. */
function leaves(edit: Edit): Edit[] {
  if (edit.kind === "object") return Object.values(edit.fields).flatMap(leaves);
  if (edit.kind === "array") return edit.items.flatMap(leaves);
  return [edit];
}

// Test-only sample values (shape checks of the editor; not clinic values).
const SAMPLES: Record<string, unknown> = {
  measurement_definitions: [{ id: "m_a", version: 1 }],
  quality_gate: { metrics: [{ metric: "components", threshold: 1, action: "block" }] },
  plausible_bbox_mm: { min: [1, 2, 3], max: [4, 5, 6] },
  zone_categories: [{ code: "z_a", name_ru: "Зона А" }],
  positive_base: { base_point_mm: [0, 0, -1.5], base_normal: [0, 0, -1], extension_mm: 2 },
  export_frame: { definition_ref: "f", axes: ["+x", "+y", "+z"], origin_offset_mm: [0, 0, 0] },
  reimport_tolerance_mm: 0.0001,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 2 },
  time_zone: "Asia/Almaty",
  second_person_config_approval: false,
  security: {
    max_failures: 1,
    window_seconds: 2,
    lock_seconds: 3,
    idle_timeout_seconds: 4,
    last_seen_write_interval_seconds: 5,
  },
};

describe("config/1 editor core", () => {
  it("knows all 19 sections and each one is NOT_SET or its type", () => {
    expect(names).toHaveLength(19);
    for (const name of names) {
      expect(sections[name]!.anyOf?.[0]).toEqual({ const: NOT_SET });
      expect(typedBranch(sections[name]!)).toBe(sections[name]!.anyOf![1]);
    }
  });

  it("opens every section with nothing filled in and refuses to build it", () => {
    for (const name of names) {
      const edit = blank(typedBranch(sections[name]!));
      for (const leaf of leaves(edit)) {
        if (leaf.kind === "text") expect(leaf.raw).toBe("");
        else if (leaf.kind === "bool" || leaf.kind === "enum") expect(leaf.value).toBeNull();
        else throw new Error("leaves are text, yes/no or choices"); // no answer, no choice
      }
      const built = build(typedBranch(sections[name]!), edit, `/sections/${name}`);
      expect(built.ok).toBe(false);
      if (!built.ok) {
        expect(built.problems.length).toBeGreaterThan(0);
        expect(built.problems.every((p) => p.reason === "missing")).toBe(true);
        expect(built.problems.every((p) => p.pointer.startsWith(`/sections/${name}`))).toBe(true);
      }
    }
  });

  it("gives vectors all their places and lists one row to start", () => {
    const base = typedBranch(sections.positive_base!);
    const edit = blank(base);
    expect(edit.kind === "object" && edit.fields.base_point_mm).toEqual({
      kind: "array",
      items: [
        { kind: "text", raw: "" },
        { kind: "text", raw: "" },
        { kind: "text", raw: "" },
      ],
    });
    expect(fixedLength(base.properties!.base_point_mm!)).toBe(3);
    const zones = blank(typedBranch(sections.zone_categories!));
    expect(zones.kind === "array" && zones.items).toHaveLength(1);
    expect(fixedLength(typedBranch(sections.zone_categories!))).toBeNull();
  });

  it("round-trips stored values unchanged", () => {
    for (const [name, value] of Object.entries(SAMPLES)) {
      const typed = typedBranch(sections[name]!);
      expect(build(typed, fromValue(typed, value))).toEqual({ ok: true, value });
    }
  });

  it("reports places that are empty or not numbers, by pointer", () => {
    const typed = typedBranch(sections.display_decimals!);
    const edit: Edit = {
      kind: "object",
      fields: {
        length_mm: { kind: "text", raw: "1.5" },
        angle_deg: { kind: "text", raw: " " },
        percent: { kind: "text", raw: " 2 " },
      },
    };
    expect(build(typed, edit, "/sections/display_decimals")).toEqual({
      ok: false,
      problems: [
        { pointer: "/sections/display_decimals/length_mm", reason: "integer" },
        { pointer: "/sections/display_decimals/angle_deg", reason: "missing" },
      ],
    });
    const tol = typedBranch(sections.reimport_tolerance_mm!);
    expect(build(tol, { kind: "text", raw: "0,5" })).toEqual({
      ok: false,
      problems: [{ pointer: "", reason: "number" }],
    });
    for (const [raw, value] of [
      ["1e-4", 1e-4],
      ["-.5", -0.5],
      ["3.", 3],
      ["12", 12],
    ] as const) {
      expect(build(tol, { kind: "text", raw })).toEqual({ ok: true, value });
    }
    expect(build(typedBranch(sections.time_zone!), { kind: "text", raw: " Asia/Almaty" })).toEqual(
      { ok: true, value: " Asia/Almaty" }, // strings go as typed; the server judges them
    );
  });

  it("an emptied list is incomplete", () => {
    const typed = typedBranch(sections.zone_categories!);
    expect(build(typed, { kind: "array", items: [] }, "/z")).toEqual({
      ok: false,
      problems: [{ pointer: "/z", reason: "missing" }],
    });
  });
});
