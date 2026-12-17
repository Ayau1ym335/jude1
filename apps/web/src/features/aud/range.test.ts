// FN-AUD-04 day range in the clinic's zone -> inclusive UTC instants (NFR-08).
import { describe, expect, it } from "vitest";

import { dayEndUtc, dayStartUtc } from "./range";

describe("clinic day range", () => {
  it("Almaty (UTC+05:00): a whole local day", () => {
    expect(dayStartUtc("2026-12-14", "Asia/Almaty")).toBe("2026-12-13T19:00:00.000000Z");
    expect(dayEndUtc("2026-12-14", "Asia/Almaty")).toBe("2026-12-14T18:59:59.999999Z");
  });

  it("UTC itself", () => {
    expect(dayStartUtc("2026-01-01", "UTC")).toBe("2026-01-01T00:00:00.000000Z");
    expect(dayEndUtc("2026-12-31", "UTC")).toBe("2026-12-31T23:59:59.999999Z");
  });

  it("a day with a clock change after midnight (Berlin, 23 h)", () => {
    expect(dayStartUtc("2026-03-29", "Europe/Berlin")).toBe("2026-03-28T23:00:00.000000Z");
    expect(dayEndUtc("2026-03-29", "Europe/Berlin")).toBe("2026-03-29T21:59:59.999999Z");
    expect(dayStartUtc("2026-10-25", "Europe/Berlin")).toBe("2026-10-24T22:00:00.000000Z");
    expect(dayEndUtc("2026-10-25", "Europe/Berlin")).toBe("2026-10-25T22:59:59.999999Z");
  });

  it("a day whose midnight is skipped starts at 01:00 (Havana)", () => {
    expect(dayStartUtc("2026-03-08", "America/Havana")).toBe("2026-03-08T05:00:00.000000Z");
    expect(dayEndUtc("2026-03-07", "America/Havana")).toBe("2026-03-08T04:59:59.999999Z");
    // east of UTC: Beirut moves 00:00 -> 01:00 (UTC+02:00 -> +03:00) on 2026-03-29
    expect(dayStartUtc("2026-03-29", "Asia/Beirut")).toBe("2026-03-28T22:00:00.000000Z");
  });

  it("a west-of-UTC zone and a non-hour offset", () => {
    expect(dayStartUtc("2026-07-01", "America/New_York")).toBe("2026-07-01T04:00:00.000000Z");
    expect(dayStartUtc("2026-07-01", "Asia/Kolkata")).toBe("2026-06-30T18:30:00.000000Z");
  });

  it("refuses anything but YYYY-MM-DD", () => {
    expect(() => dayStartUtc("14.12.2026", "Asia/Almaty")).toThrow(RangeError);
  });
});
