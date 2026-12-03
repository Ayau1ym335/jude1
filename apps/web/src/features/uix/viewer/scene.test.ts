// CT-FN-UIX-02: geometry, BVH picking hints and overlays (no WebGL needed).
import { Mesh, MeshBasicMaterial, PerspectiveCamera, Vector3 } from "three";
import { MeshBVH } from "three-mesh-bvh";
import { describe, expect, it } from "vitest";

import { decodeDisplayMesh, encodeDisplayMesh } from "./jmsh";
import { buildOverlay } from "./overlays";
import { buildSerializedBvh } from "./bvhBuild";
import { attachBvh, buildGeometry, pickHint, workerBvh } from "./scene";
import { sphereLod } from "./testMesh";

const LOD_SHA = "b".repeat(64);

function sphereScene(level = 4) {
  const geometry = buildGeometry(decodeDisplayMesh(encodeDisplayMesh(sphereLod(level))));
  const mesh = new Mesh(geometry, new MeshBasicMaterial());
  const camera = new PerspectiveCamera(35, 1, 1, 10000);
  camera.position.set(400, 0, 0); // on +x (anterior), looking at the centre
  camera.up.set(0, 0, 1);
  camera.lookAt(0, 0, 0);
  camera.updateMatrixWorld();
  return { geometry, mesh, camera };
}

describe("buildGeometry", () => {
  it("draws all N triangles of the LOD, indexed, in mm", () => {
    const { geometry } = sphereScene(4);
    expect(geometry.index?.count).toBe(3 * 2048);
    expect(geometry.boundingSphere?.radius).toBeCloseTo(75, 3);
    expect(geometry.getAttribute("normal").count).toBe(geometry.getAttribute("position").count);
  });
});

describe("pickHint", () => {
  it("gives a hint on the surface under the pointer, from the BVH", async () => {
    const { geometry, mesh, camera } = sphereScene(4);
    const bvh = await attachBvh(geometry, async () => null); // no worker in jsdom: in place
    expect(bvh).toBeInstanceOf(MeshBVH);
    expect(geometry.boundsTree).toBe(bvh);
    const hint = pickHint(mesh, camera, { x: 0, y: 0 }, LOD_SHA);
    expect(hint).not.toBeNull();
    if (!hint) return;
    expect(hint.kind).toBe("hint");
    expect(hint.lodSha).toBe(LOD_SHA);
    const [x, y, z] = hint.hint_xyz_mm;
    expect(x).toBeGreaterThan(70); // the anterior side, facing the camera
    expect(Math.abs(y) + Math.abs(z)).toBeLessThan(1e-6);
    expect(new Vector3(x, y, z).length()).toBeLessThanOrEqual(75 + 1e-4);
    expect(Object.isFrozen(hint) && Object.isFrozen(hint.hint_xyz_mm)).toBe(true);
  });

  it("returns null when the pointer misses the mesh", () => {
    const { mesh, camera } = sphereScene(2);
    expect(pickHint(mesh, camera, { x: 0.95, y: 0.95 }, LOD_SHA)).toBeNull();
  });

  it("uses the worker when there is one, and disposes it", async () => {
    const { geometry } = sphereScene(2);
    let disposed = false;
    const fake = new MeshBVH(geometry.clone());
    const bvh = await attachBvh(geometry, async () => ({
      generate: async () => fake,
      dispose: () => {
        disposed = true;
      },
    }));
    expect(bvh).toBe(fake);
    expect(disposed).toBe(true);
  });
});

describe("buildOverlay", () => {
  it("draws F_anat axes with L on +y (patient-left) and R on -y", () => {
    const axes = buildOverlay({ kind: "axes", origin: [0, 0, 10], length_mm: 100 });
    const labels = axes.children.filter((c) => "element" in c) as unknown as {
      element: HTMLElement;
      position: Vector3;
    }[];
    const byText = Object.fromEntries(labels.map((l) => [l.element.textContent, l]));
    expect(byText["Л"]?.position.toArray()).toEqual([0, 100, 10]);
    expect(byText["П"]?.position.toArray()).toEqual([0, -100, 10]);
    expect(byText["Л"]?.element.title).toBe("Левая сторона пациента");
    expect(axes.children.filter((c) => c.name.startsWith("axis-")).map((c) => c.name)).toEqual([
      "axis-x",
      "axis-y",
      "axis-z",
    ]);
  });

  it("draws server contours, planes and points as given", () => {
    const contour = buildOverlay({
      kind: "polyline",
      points: [
        [0, 0, 0],
        [1, 0, 0],
        [1, 1, 0],
      ],
      closed: true,
    });
    expect(contour.name).toBe("overlay-contour");
    const pos = (contour as Mesh).geometry.getAttribute("position");
    expect(Array.from(pos.array)).toEqual([0, 0, 0, 1, 0, 0, 1, 1, 0]);
    const plane = buildOverlay({
      kind: "plane",
      point: [0, 0, 5],
      normal: [0, 0, -2],
      size_mm: 50,
    });
    expect(plane.position.toArray()).toEqual([0, 0, 5]);
    const normal = new Vector3(0, 0, 1).applyQuaternion(plane.quaternion);
    expect(normal.z).toBeCloseTo(-1, 12);
    expect(buildOverlay({ kind: "points", points: [[1, 2, 3]] }).name).toBe("overlay-points");
  });
});

describe("the BVH worker protocol", () => {
  function fakeWorker(fail = false) {
    const posted: unknown[] = [];
    const w = {
      onmessage: null as ((e: MessageEvent) => void) | null,
      onerror: null as (() => void) | null,
      terminated: false,
      postMessage(msg: { positions: Float32Array; indices: Uint32Array }) {
        posted.push(msg);
        queueMicrotask(() =>
          w.onmessage?.({
            data: fail ? { error: "boom" } : { serialized: buildSerializedBvh(msg) },
          } as MessageEvent),
        );
      },
      terminate() {
        w.terminated = true;
      },
    };
    return { w, posted };
  }

  it("builds in the worker and picks with the deserialised tree", async () => {
    const { geometry, mesh, camera } = sphereScene(3);
    const { w, posted } = fakeWorker();
    const bvh = await attachBvh(geometry, async () => workerBvh(w as unknown as Worker));
    expect(posted).toHaveLength(1);
    expect(w.terminated).toBe(true);
    expect(geometry.boundsTree).toBe(bvh);
    const hint = pickHint(mesh, camera, { x: 0, y: 0 }, LOD_SHA);
    expect(hint?.hint_xyz_mm[0]).toBeGreaterThan(70);
  });

  it("falls back to building in place when the worker fails", async () => {
    const { geometry } = sphereScene(2);
    const { w } = fakeWorker(true);
    const bvh = await attachBvh(geometry, async () => workerBvh(w as unknown as Worker));
    expect(bvh).toBeInstanceOf(MeshBVH);
    expect(w.terminated).toBe(true);
  });
});
