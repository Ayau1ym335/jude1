// Test helpers (CT-FN-UIX-02): a synthetic display LOD and a fake API client. No patient data.
import type { JudeClient } from "@jude/contracts";
import { vi } from "vitest";

import { encodeDisplayMesh } from "./jmsh";
import { type DisplayLodMeta, sha256Hex } from "./lod";

/** A closed octahedron-based sphere of radius r (mm), subdivided `level` times: 8·4^level faces. */
export function sphereLod(
  level: number,
  r = 75,
): { positions: Float32Array; indices: Uint32Array } {
  let v: number[][] = [
    [1, 0, 0],
    [-1, 0, 0],
    [0, 1, 0],
    [0, -1, 0],
    [0, 0, 1],
    [0, 0, -1],
  ];
  let f: number[][] = [
    [0, 2, 4],
    [2, 1, 4],
    [1, 3, 4],
    [3, 0, 4],
    [2, 0, 5],
    [1, 2, 5],
    [3, 1, 5],
    [0, 3, 5],
  ];
  for (let l = 0; l < level; l += 1) {
    const mids = new Map<string, number>();
    const mid = (a: number, b: number): number => {
      const k = a < b ? `${a},${b}` : `${b},${a}`;
      const hit = mids.get(k);
      if (hit !== undefined) return hit;
      const p = v[a]!.map((x, i) => x + v[b]![i]!);
      const n = Math.hypot(p[0]!, p[1]!, p[2]!);
      v.push(p.map((x) => x / n));
      mids.set(k, v.length - 1);
      return v.length - 1;
    };
    const next: number[][] = [];
    for (const [a, b, c] of f as [number, number, number][]) {
      const ab = mid(a, b);
      const bc = mid(b, c);
      const ca = mid(c, a);
      next.push([a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]);
    }
    f = next;
  }
  v = v.map((p) => p.map((x) => x * r));
  return { positions: new Float32Array(v.flat()), indices: new Uint32Array(f.flat()) };
}

export async function lodPayload(
  level: number,
): Promise<{ meta: DisplayLodMeta; bytes: ArrayBuffer }> {
  const mesh = sphereLod(level);
  const bytes = encodeDisplayMesh(mesh);
  const sha = await sha256Hex(bytes);
  const meta: DisplayLodMeta = {
    sha256: sha,
    source_sha256: "a".repeat(64),
    format: "jude-mesh/1",
    faces: mesh.indices.length / 3,
    vertices: mesh.positions.length / 3,
    source_faces: 100000,
    decimated: true,
    target_faces: mesh.indices.length / 3,
    frame: "F_anat",
    size_bytes: bytes.byteLength,
    href: `/api/v1/blobs/${sha}`,
  };
  return { meta, bytes };
}

type Answer = { data?: unknown; error?: unknown } | Error;

/** A JudeClient whose GET answers by path template; records every call. */
export function fakeClient(answers: Record<string, Answer>): JudeClient & { calls: string[] } {
  const calls: string[] = [];
  const GET = vi.fn(async (path: string) => {
    calls.push(path);
    const a = answers[path];
    if (a instanceof Error) throw a;
    return { data: undefined, error: undefined, ...a };
  });
  const unexpected = vi.fn(async () => {
    throw new Error("the viewer never writes");
  });
  return {
    GET,
    POST: unexpected,
    PUT: unexpected,
    PATCH: unexpected,
    DELETE: unexpected,
    calls,
  } as unknown as JudeClient & {
    calls: string[];
  };
}

export const LOD_PATH = "/api/v1/cases/{case_id}/artifacts/{sha}/display-lod";
export const BLOB_PATH = "/api/v1/blobs/{sha}";
