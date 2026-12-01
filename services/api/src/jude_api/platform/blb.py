"""FN-BLB-01 Store blob by content address (TSK-BLB-01-A; FR-011, IF-04, TD-13, IDR-07).

Immutable storage of files and arrays addressed by their SHA-256:

1. the SHA-256 is computed while the data streams to a temporary object;
2. if an object with that SHA exists, the temporary object is discarded; otherwise it is moved
   to its final key. ``put`` is idempotent: putting the same bytes twice gives the same SHA and
   one object;
3. an object is never overwritten, and the application interface has **no delete**. Erasure is
   the privileged FN-BLB-04 / FN-CAS-08 procedure with its own credential.

``BlobStore`` is the IF-04 port. Adapters:

The port and its adapters live in ``jude_platform.blobs`` (shared with the worker, which
stores job outputs; TSK-UIX-02-B) and are re-exported here.

- ``FilesystemBlobStore``: the IF-04 test adapter (keys ``blobs/aa/bb/<sha>``, files read-only).
- ``HttpBlobStore``: the dev/test storage service (``tools/storage_fake``, compose
  ``JUDE_STORAGE_URL``). It verifies the hash on PUT and refuses DELETE.
- The Supabase Storage (S3 protocol) adapter, with the kind-to-bucket mapping of DS-19, comes
  with XC-FND-08 (M1). It has to keep the same guarantees, as checked by X-07.

``get`` re-hashes what it reads, so a corrupted object never reaches a caller as valid data.
Case-scoped retrieval is FN-BLB-02.

``put_blob`` is the service entry point. A storage failure raises 503 STORAGE_UNAVAILABLE, which
aborts the caller's transaction. An object written just before a rollback stays as an
unreferenced content-addressed object: harmless, and visible to re-verification (FN-BLB-03).
"""

import logging
import os

from jude_api.platform.errors import ApiError
from jude_platform.blobs import (
    CHUNK,
    SHA256_RE,
    SPOOL_MAX,
    BlobIntegrityError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreUnavailableError,
    Data,
    FilesystemBlobStore,
    HttpBlobStore,
)

__all__ = [
    "CHUNK",
    "SHA256_RE",
    "SPOOL_MAX",
    "BlobIntegrityError",
    "BlobNotFoundError",
    "BlobStore",
    "BlobStoreUnavailableError",
    "Data",
    "FilesystemBlobStore",
    "HttpBlobStore",
    "blob_store",
    "put_blob",
]

log = logging.getLogger("jude_api.blb")


def blob_store() -> BlobStore:
    """The deployment's store (dependency; overridden in tests)."""
    return HttpBlobStore(os.environ["JUDE_STORAGE_URL"])


def put_blob(store: BlobStore, data: Data) -> str:
    """FN-BLB-01: store ``data`` once, return its SHA-256; 503 STORAGE_UNAVAILABLE on failure."""
    try:
        return store.put(data)
    except BlobStoreUnavailableError:
        log.warning("blob.store_unavailable")  # no key, no bytes, no file name
        raise ApiError("STORAGE_UNAVAILABLE") from None
