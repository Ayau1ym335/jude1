// CT-FN-UIX-02: the viewer components. jsdom has no WebGL, so the drawing path runs with a
// recording renderer; the unsupported path runs with jsdom's real (absent) WebGL 2.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { DisplayLodView } from "./DisplayLodView";
import { decodeDisplayMesh } from "./jmsh";
import type { LoadedLod } from "./lod";
import type { PickHint } from "./scene";
import { BLOB_PATH, LOD_PATH, fakeClient, lodPayload } from "./testMesh";
import { Viewer, type ViewerRenderer } from "./Viewer";

const CASE = "J-0000AA01";

afterEach(cleanup);

beforeAll(() => {
  // jsdom has no pointer capture; OrbitControls calls it on every pointer down
  Element.prototype.setPointerCapture ??= () => undefined;
  Element.prototype.releasePointerCapture ??= () => undefined;
  Element.prototype.hasPointerCapture ??= () => false;
});

function recordingRenderer() {
  const r = { frames: 0, disposed: false, size: [0, 0] as [number, number] };
  const make = vi.fn((): ViewerRenderer => ({
    setSize: (w, h) => {
      r.size = [w, h];
    },
    setPixelRatio: () => undefined,
    render: () => {
      r.frames += 1;
    },
    dispose: () => {
      r.disposed = true;
    },
  }));
  return { r, make };
}

async function loaded(level = 3): Promise<LoadedLod> {
  const { meta, bytes } = await lodPayload(level);
  return { meta, mesh: decodeDisplayMesh(bytes) };
}

describe("Viewer", () => {
  it("shows the supported-browser message without WebGL 2", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    render(<Viewer lod={await loaded(1)} />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/WebGL 2/);
  });

  it("draws the LOD on demand and releases everything on unmount", async () => {
    const { r, make } = recordingRenderer();
    const lod = await loaded(3);
    const { container, unmount } = render(<Viewer lod={lod} makeRenderer={make} />);
    const host = container.querySelector("[data-faces]") as HTMLElement;
    expect(host.dataset.faces).toBe("512");
    expect(r.frames).toBeGreaterThan(0);
    expect(screen.getByLabelText("3D-вид: копия для просмотра").tagName).toBe("CANVAS");
    await waitFor(() => expect(host.dataset.bvh).toBe("ready"));
    unmount();
    expect(r.disposed).toBe(true);
  });

  it("turns a click into a pick hint, and a drag into nothing", async () => {
    const { make } = recordingRenderer();
    const hints: PickHint[] = [];
    const lod = await loaded(4);
    render(<Viewer lod={lod} makeRenderer={make} onPickHint={(h) => hints.push(h)} />);
    const canvas = screen.getByLabelText("3D-вид: копия для просмотра");
    vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 200, height: 200 }),
    );
    fireEvent.pointerDown(canvas, { clientX: 100, clientY: 100 });
    fireEvent.pointerUp(canvas, { clientX: 100, clientY: 100 });
    expect(hints).toHaveLength(1);
    expect(hints[0]?.kind).toBe("hint");
    expect(hints[0]?.lodSha).toBe(lod.meta.sha256);
    fireEvent.pointerDown(canvas, { clientX: 100, clientY: 100 });
    fireEvent.pointerUp(canvas, { clientX: 160, clientY: 100 }); // an orbit drag
    expect(hints).toHaveLength(1);
  });
});

describe("DisplayLodView", () => {
  it("loads, verifies and shows the LOD", async () => {
    const { meta, bytes } = await lodPayload(2);
    const { make } = recordingRenderer();
    const client = fakeClient({ [LOD_PATH]: { data: meta }, [BLOB_PATH]: { data: bytes } });
    const { container } = render(
      <DisplayLodView
        client={client}
        caseId={CASE}
        sourceSha={meta.source_sha256}
        makeRenderer={make}
      />,
    );
    expect(screen.getByText("Загрузка 3D-вида…")).toBeTruthy();
    await waitFor(() => expect(container.querySelector("[data-faces]")).not.toBeNull());
    expect(client.calls).toEqual([LOD_PATH, BLOB_PATH]);
  });

  it("shows a corrupt payload as an error, never on the canvas", async () => {
    const { meta, bytes } = await lodPayload(2);
    const client = fakeClient({
      [LOD_PATH]: { data: { ...meta, sha256: "c".repeat(64) } },
      [BLOB_PATH]: { data: bytes },
    });
    const { container } = render(
      <DisplayLodView client={client} caseId={CASE} sourceSha={meta.source_sha256} />,
    );
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /не совпадает с записью сервера/,
    );
    expect(container.querySelector("canvas")).toBeNull();
  });

  it("shows a refusal with the server's message", async () => {
    const error = {
      error: "CONFIG_NOT_SET",
      message_ru: "Значение не настроено",
      gates: [],
      correlation_id: "c",
    };
    render(
      <DisplayLodView
        client={fakeClient({ [LOD_PATH]: { error } })}
        caseId={CASE}
        sourceSha={"a".repeat(64)}
      />,
    );
    expect(await screen.findByText("Значение не настроено")).toBeTruthy();
  });

  it("shows an unreachable server", async () => {
    render(
      <DisplayLodView
        client={fakeClient({ [LOD_PATH]: new TypeError("offline") })}
        caseId={CASE}
        sourceSha={"a".repeat(64)}
      />,
    );
    expect((await screen.findByRole("status")).textContent).toMatch(/Сервер недоступен/);
  });
});

describe("stored coordinates come from the server only (FR-047, SAF-03)", () => {
  it("the viewer code never sends anything to the server", () => {
    const dir = __dirname;
    const sources = readdirSync(dir).filter(
      (f) => /\.tsx?$/.test(f) && !/\.test\.|testMesh/.test(f),
    );
    expect(sources.length).toBeGreaterThanOrEqual(6);
    for (const file of sources) {
      const code = readFileSync(join(dir, file), "utf8");
      expect(code, file).not.toMatch(
        /\.(POST|PUT|PATCH|DELETE)\(|method:\s*["'](POST|PUT|PATCH|DELETE)|fetch\(/,
      );
    }
  });
});
