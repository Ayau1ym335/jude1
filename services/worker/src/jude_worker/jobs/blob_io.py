"""Job blob I/O: input blobs in, output blobs out, outside the sandbox (FN-JOB-02; TSK-UIX-02-B).

The handler runs confined (no files, no network: XC-FND-09), so the worker moves the bytes:

1. **Before** the handler runs, the parent loads every input SHA of the payload (DS-17
   ``inputs``) from the blob store. The store re-hashes each read (FN-BLB-01), so a handler
   only ever sees verified bytes. They reach the handler as ``payload["input_blobs"]``
   (SHA -> bytes, read-only); decoding them is the handler's work, inside the sandbox.
2. The child **encodes** each output mesh of an OK result (pure computation, inside the
   sandbox and its limits):
   - a ``display_only`` mesh (FN-KOP-04, INV-10) as jude-mesh/1 (DS-14), with the optional
     per-vertex scalar carried as the vertex attribute ``display_scalar``;
   - any other mesh as jude-arr/1 (DS-01), byte-identical for identical geometry;
   - a handler may also return files that are not meshes (``JobOutput``: an exported STL, a
     manifest), already as bytes with their format.
3. **After** an OK outcome, the parent stores each encoded output (content-addressed, put is
   idempotent) and adds ``output_blobs`` to the job result: output name -> SHA-256, format
   and size. The domain change that references them is the completion handler's (FN-JOB-04).
   The format decides the DS-19 bucket (``FORMAT_BUCKETS``): meshes are ``artifacts``, the
   export STL and its manifest are ``exports``. A format without a bucket is refused, so a new
   job type has to say where its files belong.

Failures:
- an input that is missing or fails its hash check fails the job with BLOB_MISSING (no retry:
  the bytes will not come back by themselves; FN-BLB-03 handles the incident);
- a store that cannot be reached is an infrastructure error: an idempotent job is retried.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final

from jude_kernel.core import MeshArrays, OpResult
from jude_kernel.core.jarr import encode_mesh
from jude_kernel.k06_ops.display_lod import encode_display_mesh
from jude_platform.blobs import BlobIntegrityError, BlobNotFoundError, BlobStore, Bucket

INPUT_BLOBS: Final = "input_blobs"
DISPLAY_SCALAR: Final = "display_scalar"
FORMAT_MESH: Final = "jude-mesh/1"
FORMAT_ARR: Final = "jude-arr/1"
BLOB_MISSING: Final = "BLOB_MISSING"
FORMAT_BUCKETS: Final[Mapping[str, Bucket]] = MappingProxyType({
    FORMAT_MESH: "artifacts",
    FORMAT_ARR: "artifacts",
    "stl-binary": "exports",
    "jude-manifest/0.1": "exports",
})  # fmt: skip


@dataclass(frozen=True)
class JobOutput:
    """A handler's result plus files that are not meshes, by name: (format, bytes)."""

    result: OpResult
    files: Mapping[str, tuple[str, bytes]] = field(default_factory=dict)


class InputBlobMissingError(Exception):
    """An input SHA of the job has no valid object in the store."""


def load_inputs(store: BlobStore, payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """The payload plus ``input_blobs`` (SHA -> verified bytes) for every DS-17 input."""
    blobs: dict[str, bytes] = {}
    for sha in payload.get("inputs", []):
        if sha in blobs:
            continue
        try:
            blobs[sha] = store.get(sha)
        except (BlobNotFoundError, BlobIntegrityError):
            raise InputBlobMissingError from None
    return MappingProxyType({**payload, INPUT_BLOBS: MappingProxyType(blobs)})


def encode_output(mesh: MeshArrays) -> tuple[str, bytes]:
    """(format, bytes) of one output mesh: jude-mesh/1 when display_only, else jude-arr/1."""
    if mesh.display_only:
        scalar = mesh.vertex_attrs.get(DISPLAY_SCALAR)
        return FORMAT_MESH, encode_display_mesh(mesh, scalar)
    return FORMAT_ARR, encode_mesh(mesh)


def encode_outputs(
    result: OpResult, files: Mapping[str, tuple[str, bytes]] | None = None
) -> dict[str, tuple[str, bytes]]:
    """Every output mesh of a result, encoded, plus the handler's files, by name (sorted)."""
    out = {name: encode_output(result.outputs[name]) for name in result.outputs}
    for name, (fmt, data) in (files or {}).items():
        if name in out:
            raise ValueError(f"output {name!r} is both a mesh and a file")
        out[name] = (fmt, bytes(data))
    return dict(sorted(out.items()))


def store_outputs(
    store: BlobStore, encoded: Mapping[str, tuple[str, bytes]]
) -> dict[str, dict[str, Any]]:
    """Put every encoded output in its format's bucket; the ``output_blobs`` entry of the job
    result."""
    unknown = sorted({fmt for fmt, _ in encoded.values()} - set(FORMAT_BUCKETS))
    if unknown:
        raise ValueError(f"no bucket for output format(s) {unknown}")
    return {
        name: {"sha256": store.put(data, bucket=FORMAT_BUCKETS[fmt]), "format": fmt,
               "size_bytes": len(data)}
        for name, (fmt, data) in sorted(encoded.items())
    }  # fmt: skip
