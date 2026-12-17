// FN-UIX-05 region selection, the browser's side (TSK-UIX-05-U; FR-020, FR-050, FR-179;
// ALG-43 (a)). Pure functions, no three.js.
//
// A lasso or brush stroke becomes a polygon in the viewer's normalised device coordinates (NDC,
// x and y in [-1, 1], y up) together with the camera's view-projection matrix (row-major). The
// server resolves it on the full-resolution mesh (kernel select_in_polygon); that face set is
// the stored truth. Here the same rule runs on the display LOD only to preview the stroke
// before the server answers:
//
//   centroid c = (a + b + c) / 3; (x, y, z, w) = M · (c, 1), each row summed in the order
//   m0·cx + m1·cy + m2·cz + m3; w <= 0 (behind the camera) is never selected; otherwise the
//   point (x / w, y / w) is selected when it lies inside the polygon by the even-odd rule or on
//   its boundary.
//
// The orientation test is exact here too (a floating-point filter, then exact arithmetic on the
// doubles), so the preview's face set equals the kernel's for the same numbers. The parity
// fixture packages/contracts/fixtures/selection_vectors.json holds kernel answers that the
// preview must reproduce (TSK-UIX-05-U acceptance: "server-resolved face set equals brute-force
// projection test").

export type Ndc = readonly [number, number];
export const MAX_POLYGON_POINTS = 4096; // the server's contract bound

/** A three.js matrix (column-major `elements`) as the API's 16 numbers, row-major. */
export function rowMajor(columnMajor: ArrayLike<number>): number[] {
  const out: number[] = [];
  for (let r = 0; r < 4; r += 1) for (let c = 0; c < 4; c += 1) out.push(columnMajor[c * 4 + r]!);
  return out;
}

/** A pointer position in the canvas (CSS pixels from its top-left) as NDC, clamped to [-1, 1]. */
export function toNdc(px: number, py: number, width: number, height: number): Ndc {
  const clamp = (v: number) => Math.min(1, Math.max(-1, v));
  return [clamp((px / Math.max(width, 1)) * 2 - 1), clamp(1 - (py / Math.max(height, 1)) * 2)];
}

const view = new DataView(new ArrayBuffer(8));

/** A finite double times 2^1074, exactly, as a BigInt (every double is a dyadic rational). */
function scaled(x: number): bigint {
  view.setFloat64(0, x);
  const hi = view.getUint32(0);
  const lo = view.getUint32(4);
  const exponent = (hi >>> 20) & 0x7ff;
  let mantissa = (BigInt(hi & 0xfffff) << 32n) | BigInt(lo);
  let shift = 0; // subnormal: mantissa · 2^-1074
  if (exponent !== 0) {
    mantissa |= 1n << 52n;
    shift = exponent - 1;
  }
  const value = mantissa << BigInt(shift);
  return hi >>> 31 ? -value : value;
}

// Shewchuk's static error bound for the orientation determinant: (3 + 16 eps) eps.
const ORIENT_ERRBOUND = (3 + (16 * Number.EPSILON) / 2) * (Number.EPSILON / 2);

/**
 * Sign of (bx - ax)(y - ay) - (by - ay)(x - ax), exactly: positive when (x, y) lies left of the
 * edge a -> b. The floating-point value decides when it is clear of its error bound; otherwise
 * the doubles are evaluated exactly, so the preview agrees with the kernel's exact predicate.
 */
export function orient2d(
  ax: number,
  ay: number,
  bx: number,
  by: number,
  x: number,
  y: number,
): number {
  const left = (bx - ax) * (y - ay);
  const right = (by - ay) * (x - ax);
  const det = left - right;
  if (Math.abs(det) > ORIENT_ERRBOUND * (Math.abs(left) + Math.abs(right))) return Math.sign(det);
  const [Ax, Ay, Bx, By, X, Y] = [ax, ay, bx, by, x, y].map(scaled) as [
    bigint,
    bigint,
    bigint,
    bigint,
    bigint,
    bigint,
  ];
  const exact = (Bx - Ax) * (Y - Ay) - (By - Ay) * (X - Ax);
  return exact > 0n ? 1 : exact < 0n ? -1 : 0;
}

/** Even-odd with a closed boundary, as the kernel's `_inside`. */
export function insidePolygon(x: number, y: number, polygon: readonly Ndc[]): boolean {
  let inside = false;
  const k = polygon.length;
  for (let e = 0; e < k; e += 1) {
    const [ax, ay] = polygon[e]!;
    const [bx, by] = polygon[(e + 1) % k]!;
    const o = orient2d(ax, ay, bx, by, x, y);
    if (
      o === 0 &&
      Math.min(ax, bx) <= x &&
      x <= Math.max(ax, bx) &&
      Math.min(ay, by) <= y &&
      y <= Math.max(ay, by)
    ) {
      return true; // on the boundary
    }
    if (ay > y !== by > y && ((by > ay && o > 0) || (by < ay && o < 0))) inside = !inside;
  }
  return inside;
}

/** Faces (ascending ids) whose projected centroid lies inside or on the polygon. */
export function facesInPolygon(
  positions: ArrayLike<number>,
  indices: ArrayLike<number>,
  viewProjection: readonly number[],
  polygon: readonly Ndc[],
): number[] {
  const m = viewProjection;
  const xs = polygon.map((p) => p[0]);
  const ys = polygon.map((p) => p[1]);
  const [minX, maxX, minY, maxY] = [
    Math.min(...xs),
    Math.max(...xs),
    Math.min(...ys),
    Math.max(...ys),
  ];
  const out: number[] = [];
  for (let f = 0; f * 3 < indices.length; f += 1) {
    const [a, b, c] = [indices[f * 3]! * 3, indices[f * 3 + 1]! * 3, indices[f * 3 + 2]! * 3];
    const cx = (positions[a]! + positions[b]! + positions[c]!) / 3;
    const cy = (positions[a + 1]! + positions[b + 1]! + positions[c + 1]!) / 3;
    const cz = (positions[a + 2]! + positions[b + 2]! + positions[c + 2]!) / 3;
    const w = m[12]! * cx + m[13]! * cy + m[14]! * cz + m[15]!;
    if (!(w > 0)) continue; // behind the camera: never
    const x = (m[0]! * cx + m[1]! * cy + m[2]! * cz + m[3]!) / w;
    const y = (m[4]! * cx + m[5]! * cy + m[6]! * cz + m[7]!) / w;
    if (x < minX || x > maxX || y < minY || y > maxY) continue;
    if (insidePolygon(x, y, polygon)) out.push(f);
  }
  return out;
}

/** A lasso path (pixels) as an NDC polygon within the server's point bound. */
export function lassoPolygon(
  points: readonly { x: number; y: number }[],
  width: number,
  height: number,
): Ndc[] | null {
  const step = Math.ceil(points.length / MAX_POLYGON_POINTS);
  const kept = points.filter((_, i) => i % step === 0);
  if (kept.length < 3) return null;
  return kept.map((p) => toNdc(p.x, p.y, width, height));
}

export const BRUSH_SEGMENTS = 24; // the brush outline's vertices: a drawing resolution

/** A circular brush dab (centre and radius in pixels) as an NDC polygon. */
export function brushPolygon(
  centre: { x: number; y: number },
  radiusPx: number,
  width: number,
  height: number,
): Ndc[] {
  const out: Ndc[] = [];
  for (let i = 0; i < BRUSH_SEGMENTS; i += 1) {
    const a = (2 * Math.PI * i) / BRUSH_SEGMENTS;
    out.push(
      toNdc(centre.x + radiusPx * Math.cos(a), centre.y + radiusPx * Math.sin(a), width, height),
    );
  }
  return out;
}

export type Combine = "add" | "remove";

/** The selection after a stroke: its faces added or removed; ascending ids. */
export function combine(
  current: readonly number[],
  stroke: readonly number[],
  how: Combine,
): number[] {
  const set = new Set(current);
  for (const f of stroke) {
    if (how === "add") set.add(f);
    else set.delete(f);
  }
  return [...set].sort((a, b) => a - b);
}
