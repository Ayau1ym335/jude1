// FN-AUD-04 date filter (TSK-AUD-04-U; NFR-08). The admin picks whole days as the clinic sees
// them (its IANA zone from the active configuration); the API filters by UTC instants, both
// ends inclusive. A day is [00:00:00.000000, 23:59:59.999999] in the clinic's zone. The
// browser's own zone is never used.

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** The zone's offset from UTC at the instant `ms`, in milliseconds. */
function offsetAt(ms: number, timeZone: string): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(new Date(ms));
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    Number(parts.find((p) => p.type === type)?.value ?? "0");
  const local = Date.UTC(
    get("year"),
    get("month") - 1,
    get("day"),
    get("hour"),
    get("minute"),
    get("second"),
  );
  return local - Math.floor(ms / 1000) * 1000;
}

/**
 * The UTC instant (ms) at which `day` (YYYY-MM-DD) begins in `timeZone`: the earliest instant
 * whose local wall time is at or after the day's 00:00. The candidates use the zone's offsets a
 * day either side, so a midnight that a clock change skips (the day starts at 01:00) or repeats
 * (the first one counts) is handled.
 */
function midnight(day: string, timeZone: string, addDays = 0): number {
  const m = DAY.exec(day);
  if (m === null) throw new RangeError("a day is YYYY-MM-DD");
  const wall = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + addDays);
  const DAY_MS = 86_400_000;
  const candidates = [offsetAt(wall - DAY_MS, timeZone), offsetAt(wall + DAY_MS, timeZone)]
    .map((offset) => wall - offset)
    .filter((at) => at + offsetAt(at, timeZone) >= wall);
  return Math.min(...candidates);
}

const iso = (ms: number) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "");

/** First instant of `day` in the clinic's zone, as API UTC text. */
export function dayStartUtc(day: string, timeZone: string): string {
  return `${iso(midnight(day, timeZone))}.000000Z`;
}

/** Last instant (microsecond) of `day` in the clinic's zone, as API UTC text. */
export function dayEndUtc(day: string, timeZone: string): string {
  return `${iso(midnight(day, timeZone, 1) - 1000)}.999999Z`;
}
