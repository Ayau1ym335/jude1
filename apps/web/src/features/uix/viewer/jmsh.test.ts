// CT-FN-UIX-02 (ALG-56 pack/unpack): the jude-mesh/1 decoder against bytes written by the
// kernel's encoder (FN-KOP-04 encode_display_mesh), and its refusals.
import { describe, expect, it } from "vitest";

import { JmshFormatError, decodeDisplayMesh, encodeDisplayMesh } from "./jmsh";

// jude_kernel.k06_ops.encode_display_mesh of a tetrahedron, V = (0,0,0), (30.5,0,0),
// (0,40.25,0), (0,0,-50.125), F = (0,2,1), (0,1,3), (0,3,2), (1,2,3); with and without the
// scalar (0.5, -1.25, 2, 3.75).
const KERNEL_WITH_SCALAR =
  "4a4d53480100010004000000040000000000000000000000000000000000f441000000000000000000000000" +
  "00002142000000000000000000000000008048c2000000000200000001000000000000000100000003000000" +
  "000000000300000002000000010000000200000003000000" +
  "0000003f0000a0bf0000004000007040";
const KERNEL_PLAIN =
  "4a4d53480100000004000000040000000000000000000000000000000000f441000000000000000000000000" +
  "00002142000000000000000000000000008048c2000000000200000001000000000000000100000003000000" +
  "000000000300000002000000010000000200000003000000";

function hex(s: string): ArrayBuffer {
  const out = new Uint8Array(s.length / 2);
  for (let i = 0; i < out.length; i += 1) out[i] = parseInt(s.slice(2 * i, 2 * i + 2), 16);
  return out.buffer;
}

const POSITIONS = [0, 0, 0, 30.5, 0, 0, 0, 40.25, 0, 0, 0, -50.125];
const INDICES = [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3];

describe("decodeDisplayMesh", () => {
  it("reads the kernel's bytes exactly", () => {
    const m = decodeDisplayMesh(hex(KERNEL_WITH_SCALAR));
    expect([m.vertexCount, m.faceCount]).toEqual([4, 4]);
    expect(Array.from(m.positions)).toEqual(POSITIONS);
    expect(Array.from(m.indices)).toEqual(INDICES);
    expect(Array.from(m.scalar ?? [])).toEqual([0.5, -1.25, 2, 3.75]);
    const plain = decodeDisplayMesh(hex(KERNEL_PLAIN));
    expect(plain.scalar).toBeNull();
    expect(Array.from(plain.indices)).toEqual(INDICES);
  });

  it("round-trips through the test encoder byte for byte", () => {
    const bytes = encodeDisplayMesh({
      positions: new Float32Array(POSITIONS),
      indices: new Uint32Array(INDICES),
      scalar: new Float32Array([0.5, -1.25, 2, 3.75]),
    });
    expect(new Uint8Array(bytes)).toEqual(new Uint8Array(hex(KERNEL_WITH_SCALAR)));
  });

  it.each([
    ["short", () => new ArrayBuffer(10)],
    ["magic", () => mutate(KERNEL_PLAIN, 0, 0x58)],
    ["version", () => mutate(KERNEL_PLAIN, 4, 2)],
    ["flags", () => mutate(KERNEL_PLAIN, 6, 2)],
    ["truncated", () => hex(KERNEL_PLAIN).slice(0, -4)],
    ["trailing", () => hex(KERNEL_PLAIN + "00000000")],
    ["scalar flag without scalar", () => mutate(KERNEL_PLAIN, 6, 1)],
    ["index out of range", () => mutate(KERNEL_PLAIN, 16 + 48 + 4, 9)],
  ])("refuses a payload with a bad %s", (_name, make) => {
    expect(() => decodeDisplayMesh(make())).toThrow(JmshFormatError);
  });
});

function mutate(source: string, offset: number, value: number): ArrayBuffer {
  const bytes = new Uint8Array(hex(source));
  bytes[offset] = value;
  return bytes.buffer;
}
