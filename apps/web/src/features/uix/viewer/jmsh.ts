// jude-mesh/1 (DS-14, IF-05) decoder for the 3D viewer (FN-UIX-02 step 1; TSK-UIX-02-U).
//
// Layout, little-endian (written by the worker, FN-KOP-04):
//   "JMSH" | u16 version = 1 | u16 flags (bit 0: scalar present) | u32 nV | u32 nF
//   float32[nV*3] positions (mm, F_anat when available) | uint32[nF*3] faces
//   float32[nV] scalar (only when flag bit 0 is set)
//
// The payload is display-only (INV-10). Nothing decoded here is ever sent back as a stored
// coordinate: picks on it are hints the server resolves on the full-resolution mesh.

export const HEADER_BYTES = 16;
export const FLAG_SCALAR = 1;
const MAGIC = [0x4a, 0x4d, 0x53, 0x48]; // "JMSH"

export type DisplayMesh = {
  positions: Float32Array; // nV * 3, mm
  indices: Uint32Array; // nF * 3
  scalar: Float32Array | null; // nV, when the LOD carries a per-vertex field
  vertexCount: number;
  faceCount: number;
};

export class JmshFormatError extends Error {
  constructor(detail: string) {
    super(`jude-mesh/1: ${detail}`);
    this.name = "JmshFormatError";
  }
}

export function decodeDisplayMesh(buffer: ArrayBuffer): DisplayMesh {
  if (buffer.byteLength < HEADER_BYTES) throw new JmshFormatError("shorter than its header");
  const view = new DataView(buffer);
  for (let i = 0; i < MAGIC.length; i += 1) {
    if (view.getUint8(i) !== MAGIC[i]) throw new JmshFormatError("unknown magic");
  }
  const version = view.getUint16(4, true);
  const flags = view.getUint16(6, true);
  if (version !== 1) throw new JmshFormatError(`unknown version ${version}`);
  if ((flags & ~FLAG_SCALAR) !== 0) throw new JmshFormatError(`unknown flags ${flags}`);
  const vertexCount = view.getUint32(8, true);
  const faceCount = view.getUint32(12, true);
  const hasScalar = (flags & FLAG_SCALAR) !== 0;
  const expected =
    HEADER_BYTES + 12 * vertexCount + 12 * faceCount + (hasScalar ? 4 * vertexCount : 0);
  if (buffer.byteLength !== expected) {
    throw new JmshFormatError(`${buffer.byteLength} bytes, expected ${expected}`);
  }
  // Copies: typed-array views need 4-byte alignment, and the caller may transfer the buffer.
  const positions = readF32(view, HEADER_BYTES, vertexCount * 3);
  const indices = readU32(view, HEADER_BYTES + 12 * vertexCount, faceCount * 3);
  for (let i = 0; i < indices.length; i += 1) {
    if (indices[i]! >= vertexCount) throw new JmshFormatError("face index out of range");
  }
  const scalar = hasScalar
    ? readF32(view, HEADER_BYTES + 12 * vertexCount + 12 * faceCount, vertexCount)
    : null;
  return { positions, indices, scalar, vertexCount, faceCount };
}

function readF32(view: DataView, offset: number, count: number): Float32Array {
  const out = new Float32Array(count);
  for (let i = 0; i < count; i += 1) out[i] = view.getFloat32(offset + 4 * i, true);
  return out;
}

function readU32(view: DataView, offset: number, count: number): Uint32Array {
  const out = new Uint32Array(count);
  for (let i = 0; i < count; i += 1) out[i] = view.getUint32(offset + 4 * i, true);
  return out;
}

/** Encoder for tests and fixtures only; the server is the only producer of real payloads. */
export function encodeDisplayMesh(mesh: {
  positions: Float32Array;
  indices: Uint32Array;
  scalar?: Float32Array | null;
}): ArrayBuffer {
  const nV = mesh.positions.length / 3;
  const nF = mesh.indices.length / 3;
  const scalar = mesh.scalar ?? null;
  const size = HEADER_BYTES + 12 * nV + 12 * nF + (scalar ? 4 * nV : 0);
  const buffer = new ArrayBuffer(size);
  const view = new DataView(buffer);
  MAGIC.forEach((b, i) => view.setUint8(i, b));
  view.setUint16(4, 1, true);
  view.setUint16(6, scalar ? FLAG_SCALAR : 0, true);
  view.setUint32(8, nV, true);
  view.setUint32(12, nF, true);
  let o = HEADER_BYTES;
  mesh.positions.forEach((x) => {
    view.setFloat32(o, x, true);
    o += 4;
  });
  mesh.indices.forEach((x) => {
    view.setUint32(o, x, true);
    o += 4;
  });
  scalar?.forEach((x) => {
    view.setFloat32(o, x, true);
    o += 4;
  });
  return buffer;
}
