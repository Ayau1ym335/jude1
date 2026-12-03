// CT-FN-UIX-02: loading a display LOD. Only a payload that matches the server's record (SHA-256,
// size, face and vertex counts) is returned for drawing.
import { describe, expect, it } from "vitest";

import { encodeDisplayMesh } from "./jmsh";
import { loadDisplayLod } from "./lod";
import { BLOB_PATH, LOD_PATH, fakeClient, lodPayload, sphereLod } from "./testMesh";

const CASE = "J-0000AA01";
const SOURCE = "a".repeat(64);

describe("loadDisplayLod", () => {
  it("returns a verified LOD of N triangles", async () => {
    const { meta, bytes } = await lodPayload(3);
    const client = fakeClient({ [LOD_PATH]: { data: meta }, [BLOB_PATH]: { data: bytes } });
    const answer = await loadDisplayLod(client, CASE, SOURCE);
    expect(answer.kind).toBe("lod");
    if (answer.kind !== "lod") return;
    expect(answer.lod.mesh.faceCount).toBe(512);
    expect(answer.lod.meta).toEqual(meta);
    expect(client.calls).toEqual([LOD_PATH, BLOB_PATH]); // reads only
  });

  it("refuses bytes that do not hash to the recorded SHA", async () => {
    const { meta } = await lodPayload(2);
    const other = encodeDisplayMesh(sphereLod(1));
    const answer = await loadDisplayLod(
      fakeClient({
        [LOD_PATH]: { data: { ...meta, size_bytes: other.byteLength } },
        [BLOB_PATH]: { data: other },
      }),
      CASE,
      SOURCE,
    );
    expect(answer.kind).toBe("corrupt");
  });

  it("refuses a size or count that differs from the record", async () => {
    const { meta, bytes } = await lodPayload(2);
    for (const bad of [
      { size_bytes: meta.size_bytes + 4 },
      { faces: meta.faces - 1 },
      { vertices: meta.vertices + 1 },
    ]) {
      const answer = await loadDisplayLod(
        fakeClient({ [LOD_PATH]: { data: { ...meta, ...bad } }, [BLOB_PATH]: { data: bytes } }),
        CASE,
        SOURCE,
      );
      expect(answer.kind).toBe("corrupt");
    }
  });

  it("passes server refusals through with their code", async () => {
    for (const code of ["NOT_FOUND", "CONFIG_NOT_SET", "ROLE_FORBIDDEN"]) {
      const error = { error: code, message_ru: "—", gates: [], correlation_id: "c" };
      const answer = await loadDisplayLod(fakeClient({ [LOD_PATH]: { error } }), CASE, SOURCE);
      expect(answer).toEqual({ kind: "refused", error });
    }
    const { meta } = await lodPayload(1);
    const blobError = { error: "BLOB_MISSING", message_ru: "—", gates: [], correlation_id: "c" };
    const answer = await loadDisplayLod(
      fakeClient({ [LOD_PATH]: { data: meta }, [BLOB_PATH]: { error: blobError } }),
      CASE,
      SOURCE,
    );
    expect(answer).toEqual({ kind: "refused", error: blobError });
  });

  it("reports an unreachable server", async () => {
    expect(
      (await loadDisplayLod(fakeClient({ [LOD_PATH]: new TypeError("offline") }), CASE, SOURCE))
        .kind,
    ).toBe("unavailable");
    const { meta } = await lodPayload(1);
    const answer = await loadDisplayLod(
      fakeClient({ [LOD_PATH]: { data: meta }, [BLOB_PATH]: new TypeError("offline") }),
      CASE,
      SOURCE,
    );
    expect(answer.kind).toBe("unavailable");
  });
});
