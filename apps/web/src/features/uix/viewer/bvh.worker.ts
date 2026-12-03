// Web Worker: builds the picking BVH off the main thread (TD-17). See bvhBuild.ts.
import { type BvhReply, type BvhRequest, buildSerializedBvh } from "./bvhBuild";

type WorkerScope = {
  onmessage: ((event: MessageEvent<BvhRequest>) => void) | null;
  postMessage(message: BvhReply): void;
};

const scope = self as unknown as WorkerScope;

scope.onmessage = (event) => {
  try {
    scope.postMessage({ serialized: buildSerializedBvh(event.data) });
  } catch (e) {
    scope.postMessage({ error: e instanceof Error ? e.message : "bvh build failed" });
  }
};
