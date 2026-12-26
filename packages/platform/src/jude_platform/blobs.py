"""Content-addressed blob store client (IF-04 v1), shared by the API and the worker.

Moved here from ``jude_api.platform.blb`` (TSK-UIX-02-B) so that the worker can load job input
blobs and store job outputs without importing the API (the two services talk only through the
job queue). The guarantees are those of FN-BLB-01:

- ``put`` hashes while it streams, is idempotent (same bytes, same SHA, one object) and never
  overwrites; the interface has **no delete**;
- ``get`` re-hashes what it reads, so a corrupted object never reaches a caller as valid data
  (``BlobIntegrityError``); a missing one raises ``BlobNotFoundError``;
- an unreachable or failing store raises ``BlobStoreUnavailableError``.

Every object goes to one of the five DS-19 buckets (``put(data, bucket=...)``, the
``data.artifact.bucket`` the caller records). Reads are by SHA alone.

Adapters:
- ``FilesystemBlobStore``: the IF-04 test adapter;
- ``HttpBlobStore``: the dev/test storage service;
- ``SupabaseBlobStore``: Supabase Storage, the production store (XC-FND-08). It keeps the
  buckets apart, authenticates as a storage account that may only insert and read (X-07,
  IDR-07), and still never overwrites.

The first two keep one namespace: the bucket matters only where access, retention and
erasure differ, which is the deployed store.
"""

from collections.abc import Callable, Iterator, Mapping
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import IO, Final, Literal, Protocol, get_args
import urllib.parse

SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")
CHUNK: Final = 1024 * 1024
SPOOL_MAX: Final = 8 * 1024 * 1024  # larger uploads spill to a temporary file
TIMEOUT_S: Final = 30.0

Data = bytes | IO[bytes]
Bucket = Literal["scans", "artifacts", "exports", "reports", "prescriptions"]  # DS-19, zones §3.1
BUCKETS: Final[tuple[Bucket, ...]] = get_args(Bucket)


class BlobStoreUnavailableError(Exception):
    """The store could not be reached or failed: STORAGE_UNAVAILABLE for the caller."""


class BlobNotFoundError(KeyError):
    """No object with this SHA-256."""


class BlobIntegrityError(Exception):
    """The stored bytes do not hash to their key (corruption); never returned as data."""


class BlobStore(Protocol):
    """IF-04 v1 (without purge, which is not part of the application interface)."""

    def put(self, data: Data, *, bucket: Bucket) -> str: ...

    def exists(self, sha: str) -> bool: ...

    def get(self, sha: str) -> bytes: ...


def _check_bucket(bucket: str) -> Bucket:
    if bucket not in BUCKETS:
        raise ValueError(f"unknown bucket {bucket!r}")
    return bucket


def _check_key(sha: str) -> str:
    if not SHA256_RE.fullmatch(sha):
        raise ValueError("blob key must be a lowercase hex SHA-256")
    return sha


@contextlib.contextmanager
def _spooled(data: Data) -> Iterator[tuple[str, int, IO[bytes]]]:
    """(sha256, size, readable stream at 0), hashing while copying once."""
    h, size = hashlib.sha256(), 0
    with tempfile.SpooledTemporaryFile(max_size=SPOOL_MAX) as tmp:
        if isinstance(data, bytes):
            h.update(data)
            tmp.write(data)
            size = len(data)
        else:
            while chunk := data.read(CHUNK):
                h.update(chunk)
                tmp.write(chunk)
                size += len(chunk)
        tmp.seek(0)
        yield h.hexdigest(), size, tmp


def _verified(sha: str, content: bytes) -> bytes:
    if hashlib.sha256(content).hexdigest() != sha:
        raise BlobIntegrityError(sha)
    return content


class FilesystemBlobStore:
    """Content-addressed files under ``root``: ``blobs/aa/bb/<sha>``, written once, read-only."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, sha: str) -> Path:
        _check_key(sha)
        return self.root / "blobs" / sha[:2] / sha[2:4] / sha

    def put(self, data: Data, *, bucket: Bucket) -> str:
        _check_bucket(bucket)  # one namespace here; the bucket is still validated
        try:
            with _spooled(data) as (sha, _size, stream):
                final = self.path(sha)
                if final.is_file():
                    return sha  # identical content already stored: discard the temporary
                final.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=final.parent, prefix=".tmp-")
                try:
                    with os.fdopen(fd, "wb") as fh:
                        shutil.copyfileobj(stream, fh, CHUNK)
                        fh.flush()
                        os.fsync(fh.fileno())
                    if os.name == "posix":  # Windows cannot unlink a read-only temp name
                        os.chmod(tmp, 0o444)  # the link shares the mode: final is read-only
                    # link() fails if the key exists: a concurrent writer of the same bytes
                    # won, and nothing is ever replaced (rename() would overwrite).
                    with contextlib.suppress(FileExistsError):
                        os.link(tmp, final)
                finally:
                    os.unlink(tmp)
                return sha
        except OSError as exc:
            raise BlobStoreUnavailableError(type(exc).__name__) from exc

    def exists(self, sha: str) -> bool:
        try:
            return self.path(sha).is_file()
        except OSError as exc:
            raise BlobStoreUnavailableError(type(exc).__name__) from exc

    def get(self, sha: str) -> bytes:
        try:
            content = self.path(sha).read_bytes()
        except FileNotFoundError:
            raise BlobNotFoundError(sha) from None
        except OSError as exc:
            raise BlobStoreUnavailableError(type(exc).__name__) from exc
        return _verified(sha, content)


class HttpBlobStore:
    """Client of the content-addressed HTTP store (PUT/GET/HEAD /blobs/<sha>, no DELETE)."""

    def __init__(self, base_url: str, timeout_s: float = TIMEOUT_S) -> None:
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("blob store URL must be http(s)://host[:port]")
        self.parts, self.timeout_s = parts, timeout_s

    def _connection(self) -> http.client.HTTPConnection:
        cls = (
            http.client.HTTPSConnection
            if self.parts.scheme == "https"
            else http.client.HTTPConnection
        )
        return cls(self.parts.hostname or "", self.parts.port, timeout=self.timeout_s)

    def _request(
        self, method: str, sha: str, body: IO[bytes] | None = None, size: int = 0
    ) -> tuple[int, bytes]:
        path = f"{self.parts.path.rstrip('/')}/blobs/{_check_key(sha)}"
        conn = self._connection()
        try:
            headers = {"Content-Length": str(size)} if body is not None else {}
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            return r.status, r.read()
        except (OSError, http.client.HTTPException) as exc:
            raise BlobStoreUnavailableError(type(exc).__name__) from exc
        finally:
            conn.close()

    def put(self, data: Data, *, bucket: Bucket) -> str:
        _check_bucket(bucket)  # one namespace here; the bucket is still validated
        with _spooled(data) as (sha, size, stream):
            status, _ = self._request("PUT", sha, stream, size)
        if status not in (200, 201):  # 201 stored, 200 already present (not rewritten)
            raise BlobStoreUnavailableError(f"PUT answered {status}")
        return sha

    def exists(self, sha: str) -> bool:
        status, _ = self._request("HEAD", sha)
        if status not in (200, 404):
            raise BlobStoreUnavailableError(f"HEAD answered {status}")
        return status == 200

    def get(self, sha: str) -> bytes:
        status, content = self._request("GET", sha)
        if status == 404:
            raise BlobNotFoundError(sha)
        if status != 200:
            raise BlobStoreUnavailableError(f"GET answered {status}")
        return _verified(sha, content)


class SupabaseAuthError(BlobStoreUnavailableError):
    """The storage account could not sign in or renew its session."""


# Storage answers its errors as HTTP 400 with the outcome in the body's "code" (X-07 probes).
NOT_FOUND_CODES: Final = frozenset({"NoSuchKey", "not_found"})
EXISTS_CODES: Final = frozenset({"KeyAlreadyExists", "Duplicate"})
AUTH_CODES: Final = frozenset({"AccessDenied", "InvalidJWT", "Unauthorized"})
# Reads try the buckets in this order (most read first); the bucket found is remembered.
READ_ORDER: Final[tuple[Bucket, ...]] = (
    "artifacts",
    "scans",
    "exports",
    "reports",
    "prescriptions",
)
RENEW_BEFORE_S: Final = 60.0
REMEMBERED_MAX: Final = 4096


def _error_code(status: int, body: bytes) -> str:
    """The Storage/Auth error code of an answer ('' for a 2xx)."""
    if 200 <= status < 300:
        return ""
    try:
        doc = json.loads(body)
    except ValueError:
        return f"HTTP{status}"
    if not isinstance(doc, dict):
        return f"HTTP{status}"
    return str(doc.get("code") or doc.get("error") or doc.get("error_code") or f"HTTP{status}")


class _Session:
    """The storage account's access token: signed in with its password, renewed before expiry
    with the refresh token, signed in again when renewal fails. Thread-safe."""

    def __init__(self, store: "SupabaseBlobStore", email: str, password: str,
                 clock: Callable[[], float]) -> None:  # fmt: skip
        self._store, self._email, self._password, self._clock = store, email, password, clock
        self._lock = threading.Lock()
        self._token: str | None = None
        self._refresh: str | None = None
        self._expires_at = 0.0

    def token(self, *, renew: bool = False) -> str:
        with self._lock:
            if renew or self._token is None or self._clock() >= self._expires_at - RENEW_BEFORE_S:
                self._sign_in()
            assert self._token is not None  # noqa: S101 - set by _sign_in or it raised
            return self._token

    def _sign_in(self) -> None:
        if self._refresh is not None:
            with contextlib.suppress(SupabaseAuthError):
                self._grant("refresh_token", {"refresh_token": self._refresh})
                return
        self._grant("password", {"email": self._email, "password": self._password})

    def _grant(self, grant: str, body: dict[str, str]) -> None:
        status, answer = self._store._call(
            "POST", f"/auth/v1/token?grant_type={grant}", json.dumps(body).encode(),
            {"Content-Type": "application/json"}, auth=False,
        )  # fmt: skip
        if status != 200:
            raise SupabaseAuthError(f"sign-in answered {_error_code(status, answer)}")
        try:
            doc = json.loads(answer)
            token, refresh, ttl = (
                doc["access_token"],
                doc["refresh_token"],
                float(doc["expires_in"]),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise SupabaseAuthError("sign-in answer without a session") from exc
        self._token, self._refresh, self._expires_at = token, refresh, self._clock() + ttl


class SupabaseBlobStore:
    """Supabase Storage (XC-FND-08; IF-04, IDR-07, X-07).

    - Objects are ``<bucket>/<sha[:2]>/<sha>`` in the five private buckets of DS-19.
    - The store signs in as the deployment's **storage account**. Its Storage policies allow
      INSERT and SELECT on those buckets and nothing else, so even this code cannot change or
      delete a stored object (X-07 run 2). The project's secret key is never used here.
    - ``put`` uploads without upsert: an existing key answers ``KeyAlreadyExists``, which means
      the identical bytes are stored already (content addressing), so put stays idempotent and
      never rewrites.
    - ``get`` re-hashes; a missing object is ``BlobNotFoundError`` only after every bucket said
      ``NoSuchKey``. Any other failure is ``BlobStoreUnavailableError``.
    - An expired or refused token is renewed once per call.
    """

    ADAPTER_VERSION: Final = "supabase-storage/1"  # recorded in the deployment record (IF-04)

    def __init__(self, url: str, apikey: str, email: str, password: str, *,
                 timeout_s: float = TIMEOUT_S,
                 clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        parts = urllib.parse.urlsplit(url)
        local = parts.hostname in ("127.0.0.1", "localhost")
        if not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and local)
        ):
            raise ValueError("Supabase URL must be https://<project> (http only on localhost)")
        if not (apikey and email and password):
            raise ValueError("Supabase storage needs the API key and the storage account")
        self.parts, self.timeout_s, self._apikey = parts, timeout_s, apikey
        self._session = _Session(self, email, password, clock)
        self._where: dict[str, Bucket] = {}

    def _call(self, method: str, path: str, body: bytes | IO[bytes] | None = None,
              headers: Mapping[str, str] | None = None, *, auth: bool = True,
              renew: bool = False) -> tuple[int, bytes]:  # fmt: skip
        conn_cls = (
            http.client.HTTPSConnection
            if self.parts.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(self.parts.hostname or "", self.parts.port, timeout=self.timeout_s)
        sent = {"apikey": self._apikey, **(headers or {})}
        if auth:
            sent["Authorization"] = f"Bearer {self._session.token(renew=renew)}"
        try:
            conn.request(method, f"{self.parts.path.rstrip('/')}{path}", body=body, headers=sent)
            r = conn.getresponse()
            return r.status, r.read()
        except (OSError, http.client.HTTPException) as exc:
            raise BlobStoreUnavailableError(type(exc).__name__) from exc
        finally:
            conn.close()

    def _storage(self, method: str, path: str, body: IO[bytes] | None = None,
                 headers: Mapping[str, str] | None = None) -> tuple[int, str, bytes]:  # fmt: skip
        """(status, error code, body); a refused token is renewed and the call made once more."""
        status, answer = self._call(method, f"/storage/v1{path}", body, headers)
        code = _error_code(status, answer)
        if code in AUTH_CODES or status in (401, 403):
            if body is not None:
                body.seek(0)
            status, answer = self._call(method, f"/storage/v1{path}", body, headers, renew=True)
            code = _error_code(status, answer)
        return status, code, answer

    @staticmethod
    def key(sha: str) -> str:
        _check_key(sha)
        return f"{sha[:2]}/{sha}"

    def _remember(self, sha: str, bucket: Bucket) -> None:
        if len(self._where) >= REMEMBERED_MAX:
            self._where.clear()
        self._where[sha] = bucket

    def _order(self, sha: str) -> tuple[Bucket, ...]:
        known = self._where.get(sha)
        return READ_ORDER if known is None else (known, *(b for b in READ_ORDER if b != known))

    def put(self, data: Data, *, bucket: Bucket) -> str:
        _check_bucket(bucket)
        with _spooled(data) as (sha, size, stream):
            headers = {"Content-Type": "application/octet-stream", "x-upsert": "false",
                       "Content-Length": str(size)}  # fmt: skip
            status, code, _ = self._storage("POST", f"/object/{bucket}/{self.key(sha)}", stream,
                                            headers)  # fmt: skip
        if status != 200 and code not in EXISTS_CODES:
            raise BlobStoreUnavailableError(f"upload answered {code}")
        self._remember(sha, bucket)
        return sha

    def exists(self, sha: str) -> bool:
        key = self.key(sha)
        for bucket in self._order(sha):
            status, code, _ = self._storage("GET", f"/object/info/authenticated/{bucket}/{key}")
            if status == 200:
                self._remember(sha, bucket)
                return True
            if code not in NOT_FOUND_CODES:
                raise BlobStoreUnavailableError(f"info answered {code}")
        return False

    def get(self, sha: str) -> bytes:
        key = self.key(sha)
        for bucket in self._order(sha):
            status, code, answer = self._storage("GET", f"/object/authenticated/{bucket}/{key}")
            if status == 200:
                self._remember(sha, bucket)
                return _verified(sha, answer)
            if code not in NOT_FOUND_CODES:
                raise BlobStoreUnavailableError(f"download answered {code}")
        raise BlobNotFoundError(sha)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "SupabaseBlobStore":
        return cls(
            env["JUDE_SUPABASE_URL"],
            env["JUDE_SUPABASE_PUBLISHABLE_KEY"],
            env["JUDE_STORAGE_ACCOUNT_EMAIL"],
            env["JUDE_STORAGE_ACCOUNT_PASSWORD"],
        )


def blob_store_from_env(env: Mapping[str, str] = os.environ) -> BlobStore:
    """The deployment's store: ``JUDE_BLOB_STORE=supabase`` (production, XC-FND-08) or the
    dev/test storage service at ``JUDE_STORAGE_URL`` (``http``, the compose default)."""
    kind = env.get("JUDE_BLOB_STORE", "http")
    if kind == "supabase":
        return SupabaseBlobStore.from_env(env)
    if kind == "http":
        return HttpBlobStore(env["JUDE_STORAGE_URL"])
    raise ValueError(f"JUDE_BLOB_STORE must be 'supabase' or 'http', not {kind!r}")
