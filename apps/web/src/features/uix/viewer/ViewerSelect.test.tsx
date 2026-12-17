// CT-FN-UIX-05 (viewer side): with a selection tool the pointer draws a lasso or brush dabs over
// the canvas; each stroke reaches the caller as an NDC polygon with the camera's view-projection
// matrix (row-major) and its LOD preview faces, computed by the same rule as the server. The
// faces the caller passes back are drawn highlighted; without a tool the canvas orbits as before.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { Mesh, Scene } from "three";

import { t } from "../../../i18n";
import { decodeDisplayMesh } from "./jmsh";
import type { LoadedLod } from "./lod";
import { BRUSH_SEGMENTS, facesInPolygon } from "./regionSelect";
import { lodPayload } from "./testMesh";
import { type Stroke, Viewer, type ViewerRenderer } from "./Viewer";

afterEach(cleanup);

beforeAll(() => {
  Element.prototype.setPointerCapture ??= () => undefined;
  Element.prototype.releasePointerCapture ??= () => undefined;
  Element.prototype.hasPointerCapture ??= () => false;
});

function capturing() {
  const seen: { scene: Scene | null } = { scene: null };
  const make = (): ViewerRenderer => ({
    setSize: () => undefined,
    setPixelRatio: () => undefined,
    render: (scene) => {
      seen.scene = scene;
    },
    dispose: () => undefined,
  });
  return { seen, make };
}

async function loaded(): Promise<LoadedLod> {
  const { meta, bytes } = await lodPayload(3);
  return { meta, mesh: decodeDisplayMesh(bytes) };
}

function layer(kind: "lasso" | "brush") {
  const el = screen.getByLabelText(
    t(kind === "lasso" ? "viewer.select.lassoLayer" : "viewer.select.brushLayer"),
  );
  vi.spyOn(el, "getBoundingClientRect").mockReturnValue(
    DOMRect.fromRect({ x: 10, y: 20, width: 200, height: 100 }),
  );
  return el;
}

describe("viewer selection tools", () => {
  it("turns a lasso into one stroke: NDC polygon, row-major matrix, preview faces", async () => {
    const { make } = capturing();
    const lod = await loaded();
    const strokes: Stroke[] = [];
    render(
      <Viewer
        lod={lod}
        makeRenderer={make}
        tool={{ kind: "lasso" }}
        onStroke={(s) => strokes.push(s)}
      />,
    );
    const el = layer("lasso");
    fireEvent.pointerDown(el, { clientX: 60, clientY: 40 }); // (50, 20) in the layer
    fireEvent.pointerMove(el, { clientX: 61, clientY: 40 }); // under 2 px: not recorded
    fireEvent.pointerMove(el, { clientX: 160, clientY: 40 });
    fireEvent.pointerMove(el, { clientX: 160, clientY: 100 });
    fireEvent.pointerMove(el, { clientX: 60, clientY: 100 });
    expect(strokes).toHaveLength(0); // nothing until the lasso closes
    fireEvent.pointerUp(el, { clientX: 60, clientY: 100 });
    expect(strokes).toHaveLength(1);
    const s = strokes[0]!;
    const want = [
      [-0.5, 0.6],
      [0.5, 0.6],
      [0.5, -0.6],
      [-0.5, -0.6],
    ];
    expect(s.polygon).toHaveLength(want.length);
    s.polygon.forEach(([x, y], i) => {
      expect(x).toBeCloseTo(want[i]![0]!, 12);
      expect(y).toBeCloseTo(want[i]![1]!, 12);
    });
    expect(s.viewProjection).toHaveLength(16);
    expect(s.viewProjection[14]).not.toBe(0); // row-major: the perspective term sits in row 3
    expect(s.viewProjection.every(Number.isFinite)).toBe(true);
    expect(s.previewFaces).toEqual(
      facesInPolygon(lod.mesh.positions, lod.mesh.indices, s.viewProjection, s.polygon),
    );
    expect(s.previewFaces.length).toBeGreaterThan(0);
    expect(s.previewFaces.length).toBeLessThan(lod.mesh.faceCount);
  });

  it("ignores a lasso of fewer than three points", async () => {
    const { make } = capturing();
    const strokes: Stroke[] = [];
    render(
      <Viewer
        lod={await loaded()}
        makeRenderer={make}
        tool={{ kind: "lasso" }}
        onStroke={(s) => strokes.push(s)}
      />,
    );
    const el = layer("lasso");
    fireEvent.pointerDown(el, { clientX: 60, clientY: 40 });
    fireEvent.pointerMove(el, { clientX: 100, clientY: 40 });
    fireEvent.pointerUp(el, { clientX: 100, clientY: 40 });
    expect(strokes).toHaveLength(0);
  });

  it("emits a brush dab on press and one per radius of travel", async () => {
    const { make } = capturing();
    const strokes: Stroke[] = [];
    render(
      <Viewer
        lod={await loaded()}
        makeRenderer={make}
        tool={{ kind: "brush", radiusPx: 20 }}
        onStroke={(s) => strokes.push(s)}
      />,
    );
    const el = layer("brush");
    fireEvent.pointerMove(el, { clientX: 50, clientY: 50 }); // hovering draws no dab
    expect(strokes).toHaveLength(0);
    fireEvent.pointerDown(el, { clientX: 110, clientY: 70 }); // the layer's centre
    expect(strokes).toHaveLength(1);
    expect(strokes[0]!.polygon).toHaveLength(BRUSH_SEGMENTS);
    expect(strokes[0]!.polygon[0]![0]).toBeCloseTo(0.2);
    fireEvent.pointerMove(el, { clientX: 125, clientY: 70 }); // 15 px: no new dab
    expect(strokes).toHaveLength(1);
    fireEvent.pointerMove(el, { clientX: 130, clientY: 70 }); // 20 px: a dab
    expect(strokes).toHaveLength(2);
    fireEvent.pointerUp(el, { clientX: 130, clientY: 70 });
    fireEvent.pointerMove(el, { clientX: 190, clientY: 70 }); // released: no dab
    expect(strokes).toHaveLength(2);
  });

  it("draws the given faces highlighted and removes them again", async () => {
    const { seen, make } = capturing();
    const lod = await loaded();
    const highlight = () => seen.scene?.getObjectByName("selection-highlight") as Mesh | undefined;
    const { rerender } = render(<Viewer lod={lod} makeRenderer={make} highlightFaces={[2, 5]} />);
    const mesh = highlight()!;
    expect(mesh).toBeTruthy();
    const index = Array.from(mesh.geometry.getIndex()!.array);
    expect(index).toEqual([
      ...Array.from(lod.mesh.indices.subarray(6, 9)),
      ...Array.from(lod.mesh.indices.subarray(15, 18)),
    ]);
    rerender(<Viewer lod={lod} makeRenderer={make} highlightFaces={[]} />);
    expect(highlight()).toBeUndefined();
  });

  it("keeps the highlight when the scene is rebuilt", async () => {
    const { seen, make } = capturing();
    const lod = await loaded();
    const faces = [1, 4];
    const { rerender } = render(<Viewer lod={lod} makeRenderer={make} highlightFaces={faces} />);
    const first = seen.scene;
    rerender(
      <Viewer
        lod={lod}
        makeRenderer={make}
        highlightFaces={faces}
        overlays={[{ kind: "points", points: [[0, 0, 0]] }]}
      />,
    );
    await waitFor(() => expect(seen.scene?.getObjectByName("selection-highlight")).toBeTruthy());
    expect(seen.scene).not.toBe(first); // a new scene, with the highlight drawn into it again
  });

  it("has no selection layer without a tool", async () => {
    const { make } = capturing();
    render(<Viewer lod={await loaded()} makeRenderer={make} />);
    expect(screen.queryByLabelText(t("viewer.select.lassoLayer"))).toBeNull();
    expect(screen.queryByLabelText(t("viewer.select.brushLayer"))).toBeNull();
  });
});
