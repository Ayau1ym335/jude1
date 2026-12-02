// Loading a display LOD for the viewer (FN-UIX-02; TSK-UIX-02-U).
//
// 1. GET /api/v1/cases/{case_id}/artifacts/{sha}/display-lod: the LOD of a case mesh at the
//    deployment's budget (TSK-UIX-02-B). 404 = not made yet; 409 CONFIG_NOT_SET = no budget.
// 2. GET /api/v1/blobs/{lod_sha} (FN-BLB-02): the jude-mesh/1 bytes, case-scoped, read logged.
// 3. The bytes must hash to the SHA the server named and have its size, and the decoded counts
//    must equal the server's face and vertex counts. A mismatch is never drawn ("corrupt").
//
// Everything shown comes from these server answers; the client computes nothing it stores.
import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

import { type DisplayMesh, JmshFormatError, decodeDisplayMesh } from "./jmsh";

export type DisplayLodMeta = components["schemas"]["DisplayLodResponse"];
export type LoadedLod = { meta: DisplayLodMeta; mesh: DisplayMesh };

export type LodAnswer =
  | { kind: "lod"; lod: LoadedLod }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "corrupt" }
  | { kind: "unavailable" };

export async function sha256Hex(bytes: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function asError(error: unknown): ErrorResponse | null {
  return error && typeof error === "object" && "error" in error ? (error as ErrorResponse) : null;
}

export async function loadDisplayLod(
  client: JudeClient,
  caseId: string,
  sourceSha: string,
): Promise<LodAnswer> {
  let meta: DisplayLodMeta;
  try {
    const { data, error } = await client.GET(
      "/api/v1/cases/{case_id}/artifacts/{sha}/display-lod",
      { params: { path: { case_id: caseId, sha: sourceSha } } },
    );
    const refusal = asError(error);
    if (refusal) return { kind: "refused", error: refusal };
    if (!data) return { kind: "unavailable" };
    meta = data;
  } catch {
    return { kind: "unavailable" };
  }

  let bytes: ArrayBuffer;
  try {
    const { data, error } = await client.GET("/api/v1/blobs/{sha}", {
      params: { path: { sha: meta.sha256 } },
      parseAs: "arrayBuffer",
    });
    const refusal = asError(error);
    if (refusal) return { kind: "refused", error: refusal };
    if (!(data instanceof ArrayBuffer)) return { kind: "unavailable" };
    bytes = data;
  } catch {
    return { kind: "unavailable" };
  }

  if (bytes.byteLength !== meta.size_bytes || (await sha256Hex(bytes)) !== meta.sha256) {
    return { kind: "corrupt" };
  }
  try {
    const mesh = decodeDisplayMesh(bytes);
    if (mesh.faceCount !== meta.faces || mesh.vertexCount !== meta.vertices) {
      return { kind: "corrupt" };
    }
    return { kind: "lod", lod: { meta, mesh } };
  } catch (e) {
    if (e instanceof JmshFormatError) return { kind: "corrupt" };
    throw e;
  }
}
