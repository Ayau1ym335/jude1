// Geometry, BVH and picking for the 3D viewer (FN-UIX-02 steps 1–2; TD-17; TSK-UIX-02-U).
//
// - The LOD is drawn as one indexed BufferGeometry in mm (F_anat when the server has a frame).
// - The BVH for picking is built in a Web Worker (three-mesh-bvh GenerateMeshBVHWorker, TD-17),
//   so a large LOD does not freeze the page; where workers do not exist it is built in place.
// - A pick is a **hint** (PickHint): the point the ray hit on the LOD. It is never stored and
//   never shown as a measurement: the server snaps it to the full-resolution mesh (FN-KAN-01)
//   and the UI displays the server's answer only (FR-047, SAF-03).
import { BufferAttribute, BufferGeometry, type Camera, type Mesh, Raycaster, Vector2 } from "three";
import { MeshBVH, acceleratedRaycast } from "three-mesh-bvh";

import type { DisplayMesh } from "./jmsh";

export type PickHint = Readonly<{
  kind: "hint";
  lodSha: string;
  hint_xyz_mm: readonly [number, number, number];
}>;

export function buildGeometry(mesh: DisplayMesh): BufferGeometry {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(mesh.positions, 3));
  geometry.setIndex(new BufferAttribute(mesh.indices, 1));
  if (mesh.scalar) geometry.setAttribute("scalar", new BufferAttribute(mesh.scalar, 1));
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return geometry;
}

type BvhWorker = { generate(geometry: BufferGeometry): Promise<MeshBVH>; dispose(): void };

async function workerFactory(): Promise<BvhWorker | null> {
  if (typeof Worker === "undefined") return null;
  const { GenerateMeshBVHWorker } = await import("three-mesh-bvh/worker");
  return new GenerateMeshBVHWorker() as BvhWorker;
}

/** Build the picking BVH (in a worker when available) and attach it to the geometry. */
export async function attachBvh(
  geometry: BufferGeometry,
  makeWorker: () => Promise<BvhWorker | null> = workerFactory,
): Promise<MeshBVH> {
  const worker = await makeWorker().catch(() => null);
  let bvh: MeshBVH;
  if (worker) {
    try {
      bvh = await worker.generate(geometry);
    } finally {
      worker.dispose();
    }
  } else {
    bvh = new MeshBVH(geometry);
  }
  geometry.boundsTree = bvh;
  return bvh;
}

/**
 * The hint under a pointer at normalised device coordinates (-1..1), or null on a miss.
 * Uses the BVH when attached (first hit only), else three's plain raycast.
 */
export function pickHint(
  mesh: Mesh,
  camera: Camera,
  ndc: { x: number; y: number },
  lodSha: string,
): PickHint | null {
  const raycaster = new Raycaster();
  raycaster.firstHitOnly = true;
  raycaster.setFromCamera(new Vector2(ndc.x, ndc.y), camera);
  mesh.raycast = acceleratedRaycast;
  const hit = raycaster.intersectObject(mesh, false)[0];
  if (!hit) return null;
  const p = hit.point.clone();
  mesh.worldToLocal(p); // the mesh frame (mm), not the scene's
  return Object.freeze({
    kind: "hint",
    lodSha,
    hint_xyz_mm: Object.freeze([p.x, p.y, p.z]) as readonly [number, number, number],
  });
}
