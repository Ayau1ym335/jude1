// FN-UIX-06 number and time formatting in the browser (TSK-UIX-06-U; NFR-09, NFR-08).
//
// Display only: a value is formatted where it is shown and is never stored rounded or
// converted. The rules are the server's (jude_api.domain.uix.formatting), digit for digit; both
// are tested against packages/contracts/fixtures/format_vectors.json.
//
// - Numbers: rounded half-even to `decimals` places, applied to the value's shortest
//   round-trip decimal form (String(x), which is also Python's repr), not its binary expansion:
//   2.675 shows as 2.68 at two places, as written. A rounded zero has no sign. A non-finite
//   value is a programming error (no stored measurement is ever NaN or infinite).
// - Times: an API time (ISO 8601 with an offset, stored in UTC) shown in the clinic's IANA
//   zone as `YYYY-MM-DD HH:MM (UTC±hh:mm)`, minutes truncated; exports use ISO 8601 UTC with
//   `Z` and microseconds.
// The precision and the zone come from the active configuration (useDisplaySettings); there is
// no built-in default.

export const MAX_DECIMALS = 6; // the config/1 range of display_decimals

/** |value| as 0.D × 10^point with D the significant digits of its shortest round-trip form. */
function decimalParts(value: number): { digits: string; point: number } {
  const text = String(Math.abs(value)); // "123.45", "0.0015", "1e-7", "1.5e+21"
  const [mantissa = "0", exp = "0"] = text.split("e");
  const [whole = "0", frac = ""] = mantissa.split(".");
  const wholeDigits = whole.replace(/^0+/, "");
  const all = (wholeDigits + frac).replace(/^0+/, "").replace(/0+$/, "");
  if (all === "") return { digits: "0", point: 1 };
  const point =
    wholeDigits.length > 0
      ? wholeDigits.length + Number(exp)
      : -(frac.length - frac.replace(/^0+/, "").length) + Number(exp);
  return { digits: all, point };
}

/** Is the digit string `tail` (the part below the last kept place) above, at or below half? */
function compareHalf(tail: string): -1 | 0 | 1 {
  const first = tail.charAt(0) || "0";
  if (first > "5") return 1;
  if (first < "5") return -1;
  return /[1-9]/.test(tail.slice(1)) ? 1 : 0;
}

/** `value` rounded half-even to `decimals` places, for display only. */
export function formatNumber(value: number, decimals: number): string {
  if (!Number.isFinite(value)) throw new RangeError("only finite values are displayed");
  if (!Number.isInteger(decimals) || decimals < 0 || decimals > MAX_DECIMALS) {
    throw new RangeError("decimals must be 0..6");
  }
  const { digits, point } = decimalParts(value);
  const keep = point + decimals; // how many of the digits lie at or above the last kept place
  let kept = "0";
  let tail = "";
  if (keep >= digits.length) kept = digits + "0".repeat(keep - digits.length);
  else if (keep > 0) [kept, tail] = [digits.slice(0, keep), digits.slice(keep)];
  else if (keep === 0) tail = digits; // below a whole unit of the last place
  // keep < 0: below a tenth of the last place, so it rounds to zero
  const half = compareHalf(tail);
  const lastOdd = Number(kept.charAt(kept.length - 1)) % 2 === 1;
  const up = tail !== "" && (half > 0 || (half === 0 && lastOdd));
  const scaled = BigInt(kept) + (up ? 1n : 0n);
  let text = scaled.toString().padStart(decimals + 1, "0");
  if (decimals > 0) text = `${text.slice(0, -decimals)}.${text.slice(-decimals)}`;
  return value < 0 && scaled !== 0n ? `-${text}` : text; // a rounded zero has no sign
}

const ISO = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$/;

/** An ISO 8601 time with its offset: whole-second instant (ms) and the six-digit fraction. */
function parseIso(iso: string): { ms: number; micros: string } {
  const m = ISO.exec(iso);
  if (m === null) throw new RangeError("times carry their offset (stored in UTC)");
  const n = (i: number) => Number(m[i] ?? "0");
  const zone = m[8] ?? "Z";
  const sign = zone.startsWith("-") ? -1 : 1;
  const offsetMin =
    zone === "Z" ? 0 : sign * (Number(zone.slice(1, 3)) * 60 + Number(zone.slice(4, 6)));
  const ms = Date.UTC(n(1), n(2) - 1, n(3), n(4), n(5), n(6)) - offsetMin * 60_000;
  return { ms, micros: `${m[7] ?? ""}000000`.slice(0, 6) };
}

const pad = (n: number) => String(n).padStart(2, "0");

/** Display time in the clinic's zone: `YYYY-MM-DD HH:MM (UTC±hh:mm)`. */
export function formatTime(iso: string, timeZone: string): string {
  const { ms } = parseIso(iso); // whole seconds: the display truncates to minutes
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
  const y = get("year");
  const mo = get("month");
  const d = get("day");
  const h = get("hour");
  const mi = get("minute");
  const offset = Math.round((Date.UTC(y, mo - 1, d, h, mi, get("second")) - ms) / 60_000);
  const abs = Math.abs(offset);
  const zone = `${offset < 0 ? "-" : "+"}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
  return `${y}-${pad(mo)}-${pad(d)} ${pad(h)}:${pad(mi)} (UTC${zone})`;
}

/** ISO 8601 in UTC with `Z` and microseconds, as stored (exports, manifests). */
export function exportTime(iso: string): string {
  const { ms, micros } = parseIso(iso);
  const t = new Date(ms);
  return (
    `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}` +
    `T${pad(t.getUTCHours())}:${pad(t.getUTCMinutes())}:${pad(t.getUTCSeconds())}.${micros}Z`
  );
}
