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
- ``SupabaseBlobStore``: Supabase Storage, the deployed store (XC-FND-08). Objects go to the
  DS-19 bucket the caller records in ``data.artifact.bucket``; the store signs in as a storage
  account that may only insert and read (X-07). ``JUDE_BLOB_STORE`` selects the adapter.

``get`` re-hashes what it reads, so a corrupted object never reaches a caller as valid data.
Case-scoped retrieval is FN-BLB-02.

``put_blob`` is the service entry point. A storage failure raises 503 STORAGE_UNAVAILABLE, which
aborts the caller's transaction. An object written just before a rollback stays as an
unreferenced content-addressed object: harmless, and visible to re-verification (FN-BLB-03).
"""

import logging

from jude_api.platform.errors import ApiError
from jude_platform.blobs import (
    BUCKETS,
    CHUNK,
    SHA256_RE,
    SPOOL_MAX,
    BlobIntegrityError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreUnavailableError,
    Bucket,
    Data,
    FilesystemBlobStore,
    HttpBlobStore,
    SupabaseBlobStore,
    blob_store_from_env,
)

__all__ = [
    "BUCKETS",
    "CHUNK",
    "SHA256_RE",
    "SPOOL_MAX",
    "BlobIntegrityError",
    "BlobNotFoundError",
    "BlobStore",
    "BlobStoreUnavailableError",
    "Bucket",
    "Data",
    "FilesystemBlobStore",
    "HttpBlobStore",
    "SupabaseBlobStore",
    "blob_store",
    "put_blob",
]

log = logging.getLogger("jude_api.blb")


def blob_store() -> BlobStore:
    """The deployment's store (dependency; overridden in tests)."""
    return blob_store_from_env()


def put_blob(store: BlobStore, data: Data, *, bucket: Bucket) -> str:
    """FN-BLB-01: store ``data`` once in ``bucket``, return its SHA-256; 503 STORAGE_UNAVAILABLE
    on failure."""
    try:
        return store.put(data, bucket=bucket)
    except BlobStoreUnavailableError:
        log.warning("blob.store_unavailable")  # no key, no bytes, no file name
        raise ApiError("STORAGE_UNAVAILABLE") from None
