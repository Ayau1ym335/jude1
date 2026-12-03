// BVH construction for picking (TD-17), shared by the Web Worker and the in-place fallback.
//
// Our own worker (bvh.worker.ts) instead of three-mesh-bvh's GenerateMeshBVHWorker: that
// worker's module graph (a worker that imports the library that spawns it) made the Next.js
// production build (Turbopack) hang. This one imports only three and three-mesh-bvh's core.
import { BufferAttribute, BufferGeometry } from "three";
import { MeshBVH, type SerializedBVH } from "three-mesh-bvh";

export type BvhRequest = { positions: Float32Array; indices: Uint32Array };
export type BvhReply = { serialized: SerializedBVH } | { error: string };

/** Build the BVH over (positions, indices) and serialise it for the main thread. */
export function buildSerializedBvh({ positions, indices }: BvhRequest): SerializedBVH {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(positions, 3));
  geometry.setIndex(new BufferAttribute(indices, 1));
  return MeshBVH.serialize(new MeshBVH(geometry));
}
