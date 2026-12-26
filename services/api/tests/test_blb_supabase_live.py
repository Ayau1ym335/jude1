"""IT-IF04-contract, live: ``SupabaseBlobStore`` against a provisioned project (XC-FND-08).

Runs only when ``JUDE_TEST_SUPABASE_LIVE=1`` and the deployment's storage variables are set
(``JUDE_SUPABASE_URL``, ``JUDE_SUPABASE_PUBLISHABLE_KEY``, ``JUDE_STORAGE_ACCOUNT_EMAIL``,
``JUDE_STORAGE_ACCOUNT_PASSWORD``). Use a scratch or staging project provisioned with
infra/supabase (runbook docs/runbooks/XC-FND-08-supabase-storage.md), never a project with real
data: every object written here is synthetic and stays (nothing can delete it but the purge
procedure).

Completion criterion: the adapter passes the contract (put twice -> same SHA, one object;
unknown key; corruption check by re-hashing), and overwrite, update, move and delete attempts
with the storage account fail, leaving the original intact.
"""

import hashlib
import io
import os
import uuid

import pytest

from jude_api.platform.blb import BlobNotFoundError, SupabaseBlobStore

VARS = ("JUDE_SUPABASE_URL", "JUDE_SUPABASE_PUBLISHABLE_KEY", "JUDE_STORAGE_ACCOUNT_EMAIL",
        "JUDE_STORAGE_ACCOUNT_PASSWORD")  # fmt: skip
pytestmark = pytest.mark.skipif(
    os.environ.get("JUDE_TEST_SUPABASE_LIVE") != "1" or not all(os.environ.get(v) for v in VARS),
    reason="live Supabase run: set JUDE_TEST_SUPABASE_LIVE=1 and the storage variables",
)


@pytest.fixture(scope="module")
def store() -> SupabaseBlobStore:
    return SupabaseBlobStore.from_env(os.environ)


def synthetic(label: str) -> bytes:
    """Fresh synthetic bytes per run, so every run stores new objects."""
    return f"XC-FND-08 live contract {label} {uuid.uuid4()} ".encode() * 64


def test_put_twice_same_sha_and_read_back(store: SupabaseBlobStore) -> None:
    data = synthetic("put-twice")
    sha = hashlib.sha256(data).hexdigest()
    assert store.put(data, bucket="artifacts") == store.put(data, bucket="artifacts") == sha
    assert store.exists(sha) and store.get(sha) == data
    fresh = SupabaseBlobStore.from_env(os.environ)  # finds it without knowing the bucket
    assert fresh.get(sha) == data


def test_each_bucket_takes_objects(store: SupabaseBlobStore) -> None:
    for bucket in ("scans", "artifacts", "exports", "reports", "prescriptions"):
        data = synthetic(bucket)
        sha = store.put(data, bucket=bucket)
        assert SupabaseBlobStore.from_env(os.environ).get(sha) == data, bucket


def test_unknown_key(store: SupabaseBlobStore) -> None:
    unknown = hashlib.sha256(synthetic("never stored")).hexdigest()
    assert not store.exists(unknown)
    with pytest.raises(BlobNotFoundError):
        store.get(unknown)


def test_the_storage_account_cannot_change_or_delete(store: SupabaseBlobStore) -> None:
    data = synthetic("immutable")
    sha = store.put(data, bucket="artifacts")
    key = f"/object/artifacts/{store.key(sha)}"
    other = synthetic("replacement")
    attempts = [
        ("POST", key, {"x-upsert": "true", "Content-Type": "application/octet-stream"}),
        ("PUT", key, {"Content-Type": "application/octet-stream"}),
        ("DELETE", key, {}),
        ("POST", "/object/move", {"Content-Type": "application/json"}),
    ]
    for method, path, headers in attempts:
        body = (
            f'{{"bucketId":"artifacts","sourceKey":"{store.key(sha)}","destinationKey":"moved/x"}}'
            .encode() if path.endswith("move") else other
        )  # fmt: skip
        sent = {**headers, "Content-Length": str(len(body))}
        status, code, _ = store._storage(method, path, io.BytesIO(body), sent)
        assert status != 200, (method, path, code)
        assert store.get(sha) == data, (method, path)  # the original is intact after each
    batch = b'{"prefixes": ["' + store.key(sha).encode() + b'"]}'
    status, _, answer = store._storage(
        "DELETE", "/object/artifacts", io.BytesIO(batch),
        {"Content-Type": "application/json", "Content-Length": str(len(batch))},
    )  # fmt: skip
    assert status != 200 or answer.strip() == b"[]"  # row-level security: nothing deleted
    assert store.get(sha) == data
