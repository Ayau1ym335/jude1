// CT-FN-UIX-06: the browser formats numbers and times digit for digit like the server
// (jude_api.domain.uix.formatting); both run the shared vectors.
import { describe, expect, it } from "vitest";

import vectors from "../../../../../packages/contracts/fixtures/format_vectors.json";
import { MAX_DECIMALS, exportTime, formatNumber, formatTime } from "./format";

describe("numbers (half-even on the shortest round-trip form)", () => {
  it.each(vectors.numbers)("$value at $decimals places -> $text", ({ value, decimals, text }) => {
    expect(formatNumber(value, decimals)).toBe(text);
  });

  it("keeps every digit the decimals ask for, in plain notation", () => {
    expect(formatNumber(1.5e21, 0)).toBe("1500000000000000000000");
    expect(formatNumber(2.5e-7, 6)).toBe("0.000000");
    expect(formatNumber(5e-7, 6)).toBe("0.000000"); // exactly half below the last place: even
    expect(formatNumber(5.1e-7, 6)).toBe("0.000001");
    expect(formatNumber(-0, 2)).toBe("0.00");
    expect(formatNumber(0.5, 0)).toBe("0");
    expect(formatNumber(0.51, 0)).toBe("1");
    expect(formatNumber(9.995, 2)).toBe("10.00"); // carry into a new digit
    expect(formatNumber(-9.995, 2)).toBe("-10.00");
  });

  it("refuses what no stored value can be, and decimals outside config/1", () => {
    for (const bad of [NaN, Infinity, -Infinity]) expect(() => formatNumber(bad, 2)).toThrow();
    for (const d of [-1, MAX_DECIMALS + 1, 1.5]) expect(() => formatNumber(1, d)).toThrow();
  });
});

describe("times (UTC stored, clinic zone shown, ISO UTC exported)", () => {
  it.each(vectors.times)("$utc in $time_zone", ({ utc, time_zone, display, export: iso }) => {
    expect(formatTime(utc, time_zone)).toBe(display);
    expect(exportTime(utc)).toBe(iso);
  });

  it("accepts an explicit offset and normalises exports to UTC", () => {
    expect(formatTime("2026-12-07T14:05:30.5+05:00", "UTC")).toBe("2026-12-07 09:05 (UTC+00:00)");
    expect(exportTime("2026-12-07T14:05:30.5+05:00")).toBe("2026-12-07T09:05:30.500000Z");
  });

  it("refuses a time without its offset", () => {
    expect(() => formatTime("2026-12-07T09:05:00", "UTC")).toThrow();
    expect(() => exportTime("07.12.2026 09:05")).toThrow();
  });
});
