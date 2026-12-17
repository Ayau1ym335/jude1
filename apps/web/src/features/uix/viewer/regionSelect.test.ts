// UT-FN-UIX-05: the browser's preview of a stroke equals the server's (kernel) answer on the
// parity vectors (TSK-UIX-05-U acceptance), and the stroke geometry helpers keep the API's
// conventions (NDC y up, row-major matrix, 3..4096 points).
import { describe, expect, it } from "vitest";

import vectors from "../../../../../../packages/contracts/fixtures/selection_vectors.json";
import {
  BRUSH_SEGMENTS,
  MAX_POLYGON_POINTS,
  brushPolygon,
  combine,
  facesInPolygon,
  insidePolygon,
  lassoPolygon,
  orient2d,
  rowMajor,
  toNdc,
  type Ndc,
} from "./regionSelect";

type Mesh = { positions: number[][]; faces: number[][] };

describe("selection preview parity with the kernel", () => {
  const meshes = vectors.meshes as Record<string, Mesh>;
  for (const c of vectors.cases) {
    it(c.name, () => {
      const mesh = meshes[c.mesh]!;
      const got = facesInPolygon(
        Float32Array.from(mesh.positions.flat()),
        Uint32Array.from(mesh.faces.flat()),
        c.view_projection,
        c.polygon as unknown as Ndc[],
      );
      expect(got).toEqual(c.face_ids);
    });
  }

  it("covers empty, partial, full and culled answers", () => {
    const sizes = vectors.cases.map((c) => c.face_ids.length);
    expect(sizes).toContain(0);
    expect(Math.max(...sizes)).toBe(128);
  });
});

describe("stroke geometry", () => {
  it("converts pixels to NDC with y up, clamped to the canvas", () => {
    expect(toNdc(0, 0, 200, 100)).toEqual([-1, 1]);
    expect(toNdc(200, 100, 200, 100)).toEqual([1, -1]);
    expect(toNdc(50, 75, 200, 100)).toEqual([-0.5, -0.5]);
    expect(toNdc(-30, 500, 200, 100)).toEqual([-1, -1]);
  });

  it("writes a column-major matrix row by row", () => {
    const columnMajor = Array.from({ length: 16 }, (_, i) => i);
    expect(rowMajor(columnMajor)).toEqual([0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15]);
  });

  it("decides orientation exactly where floating point cannot", () => {
    expect(orient2d(0, 0, 1, 0, 0.5, 1)).toBe(1);
    expect(orient2d(0, 0, 1, 0, 0.5, -1)).toBe(-1);
    expect(orient2d(0, 0, 1, 1, 0.5, 0.5)).toBe(0);
    // a point 1 ulp off the line y = x near 0.1: floating point gives 0, the exact sign does not
    const x = 0.1;
    const above = x + Number.EPSILON / 16;
    expect((1 - 0) * (above - 0) - (1 - 0) * (x - 0)).not.toBe(0); // sanity: they differ
    expect(orient2d(0, 0, 3, 3, x, above)).toBe(1);
    expect(orient2d(0, 0, 3, 3, above, x)).toBe(-1);
    expect(orient2d(-0.7, 0.6, 0.7, -0.6, 0.35, -0.3)).toBe(0); // on the bowtie's edge
  });

  it("counts a point on the outline as inside, and uses the even-odd rule", () => {
    const square: Ndc[] = [
      [-0.5, -0.5],
      [0.5, -0.5],
      [0.5, 0.5],
      [-0.5, 0.5],
    ];
    expect(insidePolygon(0, 0, square)).toBe(true);
    expect(insidePolygon(0.5, 0.1, square)).toBe(true); // on an edge
    expect(insidePolygon(-0.5, -0.5, square)).toBe(true); // a corner
    expect(insidePolygon(0.6, 0, square)).toBe(false);
    const bowtie: Ndc[] = [
      [-0.5, -0.5],
      [0.5, 0.5],
      [0.5, -0.5],
      [-0.5, 0.5],
    ];
    expect(insidePolygon(0.3, 0, bowtie)).toBe(true);
    expect(insidePolygon(0, 0.3, bowtie)).toBe(false);
  });

  it("never selects a face behind the camera", () => {
    // w = -cz: the face at z = +1 lies behind, the one at z = -1 in front
    const vp = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, -1, 0];
    const positions = [0, 0, 1, 0.1, 0, 1, 0, 0.1, 1, 0, 0, -1, 0.1, 0, -1, 0, 0.1, -1];
    const full: Ndc[] = [
      [-1, -1],
      [1, -1],
      [1, 1],
      [-1, 1],
    ];
    expect(facesInPolygon(positions, [0, 1, 2, 3, 4, 5], vp, full)).toEqual([1]);
  });

  it("makes a lasso of at least 3 and at most 4096 points", () => {
    expect(
      lassoPolygon(
        [
          { x: 0, y: 0 },
          { x: 1, y: 1 },
        ],
        10,
        10,
      ),
    ).toBeNull();
    const many = Array.from({ length: 10000 }, (_, i) => ({ x: i % 100, y: i % 37 }));
    const poly = lassoPolygon(many, 100, 100)!;
    expect(poly.length).toBeLessThanOrEqual(MAX_POLYGON_POINTS);
    expect(poly.length).toBeGreaterThan(MAX_POLYGON_POINTS / 2);
    expect(lassoPolygon(many.slice(0, 3), 100, 100)).toHaveLength(3);
  });

  it("makes a brush dab a circle of the given pixel radius", () => {
    const dab = brushPolygon({ x: 100, y: 50 }, 20, 200, 100);
    expect(dab).toHaveLength(BRUSH_SEGMENTS);
    expect(dab[0]![0]).toBeCloseTo(0.2); // (100 + 20) / 200 * 2 - 1
    expect(dab[0]![1]).toBeCloseTo(0);
    expect(dab[BRUSH_SEGMENTS / 4]![1]).toBeCloseTo(-0.4); // 20 px down = -0.4 in NDC y
  });

  it("adds and removes a stroke's faces, ascending", () => {
    expect(combine([5, 1], [3, 1], "add")).toEqual([1, 3, 5]);
    expect(combine([1, 3, 5], [3, 9], "remove")).toEqual([1, 5]);
  });
});
