"""UT-FN-BLB-01 / IT-IF04-contract: content-addressed blob store (TSK-BLB-01-A, XC-FND-08;
FR-011, IF-04, SEC-08).

Completion criteria: put twice -> same SHA, one object (FN-BLB-01); the Supabase adapter passes
the same contract tests as the filesystem adapter, and overwrite/delete attempts fail
(XC-FND-08). Every adapter runs against real I/O: the filesystem adapter under tmp_path, the
HTTP adapter against tools/storage_fake, the Supabase adapter against the Supabase fake of
tools/storage_fake (which answers as the real service did in X-07). The live run against a
scratch project is test_blb_supabase_live.py.
"""

from collections.abc import Iterator
import hashlib
import io
import os
from pathlib import Path
import socket
import threading

import pytest

from jude_api.platform.blb import (
    SPOOL_MAX,
    BlobIntegrityError,
    BlobNotFoundError,
    BlobStore,
    BlobStoreUnavailableError,
    FilesystemBlobStore,
    HttpBlobStore,
    SupabaseBlobStore,
    put_blob,
)
from jude_api.platform.errors import ApiError
from jude_storage_fake.server import blob_path, make_server
from jude_storage_fake.supabase import FakeSupabase, make_supabase_server

DATA = b"solid\x00binary\xffpayload" * 100
SHA = hashlib.sha256(DATA).hexdigest()


def objects(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[tuple[HttpBlobStore, Path]]:
    root = tmp_path / "fake"
    server = make_server("127.0.0.1", 0, root)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield HttpBlobStore(f"http://127.0.0.1:{server.server_address[1]}"), root
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def supabase(tmp_path: Path) -> Iterator[tuple[SupabaseBlobStore, FakeSupabase]]:
    fake = FakeSupabase(tmp_path / "supabase", apikey="sb_publishable_test",
                        email="storage@test.invalid", password="test-only-password")  # fmt: skip  # noqa: S106 - test credential of the fake
    server = make_supabase_server(fake)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        yield SupabaseBlobStore(url, fake.apikey, fake.email, fake.password), fake
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(params=["filesystem", "http", "supabase"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[BlobStore, Path]]:
    if request.param == "filesystem":
        root = tmp_path / "fs"
        yield FilesystemBlobStore(root), root
    elif request.param == "http":
        yield request.getfixturevalue("fake")
    else:
        s, fake = request.getfixturevalue("supabase")
        yield s, fake.root


def test_completion_criterion_put_twice_same_sha_one_object(store: tuple[BlobStore, Path]) -> None:
    s, root = store
    assert s.put(DATA, bucket="artifacts") == s.put(DATA, bucket="artifacts") == SHA
    assert len(objects(root)) == 1
    assert s.exists(SHA) and s.get(SHA) == DATA


def test_stream_and_bytes_give_the_same_address(store: tuple[BlobStore, Path]) -> None:
    s, root = store
    if isinstance(s, HttpBlobStore | SupabaseBlobStore) and os.name != "posix":
        # Windows dev hosts truncate large loopback responses of the stdlib test server (19 s
        # stall, then reset; curl too). Linux (CI, containers) serves 9 MB correctly.
        pytest.skip("large HTTP bodies over Windows loopback")
    big = os.urandom(SPOOL_MAX + 12345)  # spills the spool to a temporary file
    assert (
        s.put(io.BytesIO(big), bucket="artifacts")
        == hashlib.sha256(big).hexdigest()
        == s.put(big, bucket="artifacts")
    )
    assert (
        s.put(b"", bucket="artifacts") == hashlib.sha256(b"").hexdigest()
    )  # the empty blob is a blob too
    assert len(objects(root)) == 2 and s.get(hashlib.sha256(big).hexdigest()) == big


def test_concurrent_puts_of_the_same_bytes_leave_one_object(
    store: tuple[BlobStore, Path],
) -> None:
    s, root = store
    barrier, shas = threading.Barrier(8), []

    def put() -> None:
        barrier.wait()
        shas.append(s.put(DATA, bucket="artifacts"))

    threads = [threading.Thread(target=put) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert shas == [SHA] * 8
    assert len(objects(root)) == 1  # no second object, no temporary left behind


def test_unknown_key_and_bad_key(store: tuple[BlobStore, Path]) -> None:
    s, _ = store
    unknown = hashlib.sha256(b"never stored").hexdigest()
    assert not s.exists(unknown)
    with pytest.raises(BlobNotFoundError):
        s.get(unknown)
    for bad in ("ABC", SHA.upper(), SHA[:-1], "../" + SHA[3:]):
        with pytest.raises(ValueError):
            s.exists(bad)


def stored_file(s: BlobStore, root: Path, sha: str) -> Path:
    if isinstance(s, FilesystemBlobStore):
        return s.path(sha)
    if isinstance(s, SupabaseBlobStore):
        return root / "artifacts" / s.key(sha)
    return blob_path(root, sha)


def test_never_overwritten_and_corruption_is_detected(store: tuple[BlobStore, Path]) -> None:
    s, root = store
    s.put(DATA, bucket="artifacts")
    path = stored_file(s, root, SHA)
    path.chmod(0o644)
    path.write_bytes(b"bit rot")  # simulate corruption at rest
    assert s.put(DATA, bucket="artifacts") == SHA
    assert path.read_bytes() == b"bit rot"  # an existing object is never rewritten
    with pytest.raises(BlobIntegrityError):
        s.get(SHA)  # never handed out as valid data


def test_the_application_interface_has_no_delete() -> None:
    for cls in (BlobStore, FilesystemBlobStore, HttpBlobStore, SupabaseBlobStore):
        names = {n for n in dir(cls) if not n.startswith("_")}
        assert not names & {"delete", "remove", "purge", "unlink", "overwrite"}, cls


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX (production runs Linux)")
def test_stored_files_are_read_only(tmp_path: Path) -> None:
    s = FilesystemBlobStore(tmp_path)
    s.put(DATA, bucket="artifacts")
    assert s.path(SHA).stat().st_mode & 0o222 == 0
    assert s.path(SHA).relative_to(tmp_path).parts == ("blobs", SHA[:2], SHA[2:4], SHA)


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_storage_failure_is_503_storage_unavailable(tmp_path: Path) -> None:
    down = HttpBlobStore(f"http://127.0.0.1:{closed_port()}", timeout_s=2)
    blocked = tmp_path / "not-a-directory"
    blocked.write_bytes(b"")
    for s in (down, FilesystemBlobStore(blocked)):
        with pytest.raises(BlobStoreUnavailableError):
            s.put(DATA, bucket="artifacts")
        with pytest.raises(ApiError) as exc:
            put_blob(s, DATA, bucket="artifacts")
        assert exc.value.code == "STORAGE_UNAVAILABLE"
    with pytest.raises(BlobStoreUnavailableError):
        down.exists(SHA)


def test_put_blob_returns_the_address(tmp_path: Path) -> None:
    assert put_blob(FilesystemBlobStore(tmp_path), DATA, bucket="artifacts") == SHA


@pytest.mark.parametrize("url", ["ftp://host", "storage-fake:9000", "http://"])
def test_store_url_must_be_http(url: str) -> None:
    with pytest.raises(ValueError):
        HttpBlobStore(url)


# --- Supabase Storage (XC-FND-08) ---------------------------------------------------------------


def test_every_adapter_refuses_an_unknown_bucket(store: tuple[BlobStore, Path]) -> None:
    s, root = store
    with pytest.raises(ValueError):
        s.put(DATA, bucket="patients")  # type: ignore[arg-type]
    assert objects(root) == []


def test_supabase_keeps_the_buckets_apart_and_reads_by_sha(
    supabase: tuple[SupabaseBlobStore, FakeSupabase],
) -> None:
    s, fake = supabase
    scan, prescription = b"synthetic scan bytes", b"synthetic prescription document"
    a, b = s.put(scan, bucket="scans"), s.put(prescription, bucket="prescriptions")
    assert fake.path("scans", s.key(a)).read_bytes() == scan
    assert fake.path("prescriptions", s.key(b)).read_bytes() == prescription
    assert not fake.path("artifacts", s.key(a)).exists()
    fresh = SupabaseBlobStore(s.parts.geturl(), fake.apikey, fake.email, fake.password)
    assert fresh.get(b) == prescription and fresh.exists(a)  # found without being told where


def test_supabase_put_never_overwrites_or_deletes(
    supabase: tuple[SupabaseBlobStore, FakeSupabase],
) -> None:
    s, fake = supabase
    s.put(DATA, bucket="artifacts")
    s.get(SHA)
    s.exists(SHA)
    sent = [(method, headers.get("x-upsert")) for method, _path, headers in fake.requests]
    assert {m for m, _ in sent} <= {"POST", "GET"}  # no PUT (update), no DELETE
    assert all(upsert == "false" for m, upsert in sent if m == "POST")


def test_supabase_storage_account_cannot_change_a_stored_object(
    supabase: tuple[SupabaseBlobStore, FakeSupabase],
) -> None:
    # The adapter has no such call; this is what its credential gets when anything tries (X-07).
    s, _ = supabase
    s.put(DATA, bucket="artifacts")
    key = f"/object/artifacts/{s.key(SHA)}"
    attempts = [
        ("POST", key, {"x-upsert": "true"}),
        ("PUT", key, {}),
        ("DELETE", key, {}),
        ("POST", "/object/move", {"Content-Type": "application/json"}),
    ]
    other = b"other bytes"
    for method, path, headers in attempts:
        sent = {**headers, "Content-Length": str(len(other))}
        status, code, _ = s._storage(method, path, io.BytesIO(other), sent)
        assert status == 400 and code in {"AccessDenied", "NoSuchKey"}, (method, path, code)
    assert s.get(SHA) == DATA


def test_supabase_renews_an_expired_or_refused_session(
    supabase: tuple[SupabaseBlobStore, FakeSupabase],
) -> None:
    s, fake = supabase
    s.put(DATA, bucket="artifacts")
    assert fake.grants == {"password": 1, "refresh_token": 0}
    fake.revoke()  # the token is refused from now on
    assert s.get(SHA) == DATA  # renewed once, then answered
    assert fake.grants == {"password": 1, "refresh_token": 1}
    s.get(SHA)
    assert fake.grants["refresh_token"] == 1  # the renewed token is kept


def test_supabase_renews_before_the_token_expires(tmp_path: Path) -> None:
    now = [0.0]
    fake = FakeSupabase(tmp_path, apikey="k", email="e@test.invalid", password="p",  # noqa: S106 - test credential
                        expires_in=600)  # fmt: skip
    server = make_supabase_server(fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        s = SupabaseBlobStore(f"http://127.0.0.1:{server.server_address[1]}", "k",
                              "e@test.invalid", "p", clock=lambda: now[0])  # fmt: skip
        s.exists(SHA)
        now[0] = 545.0  # within a minute of expiry (renewal from 540 s)
        s.exists(SHA)
        assert fake.grants == {"password": 1, "refresh_token": 1}
        assert not [r for r in fake.requests if "Bearer" not in r[2].get("Authorization", "")]
    finally:
        server.shutdown()
        server.server_close()


def test_supabase_sign_in_failure_is_storage_unavailable(
    supabase: tuple[SupabaseBlobStore, FakeSupabase],
) -> None:
    _, fake = supabase
    url = f"http://127.0.0.1:{supabase[0].parts.port}"
    wrong = SupabaseBlobStore(url, fake.apikey, fake.email, "not-the-password")
    with pytest.raises(BlobStoreUnavailableError):
        wrong.exists(SHA)
    with pytest.raises(ApiError) as exc:
        put_blob(wrong, DATA, bucket="scans")
    assert exc.value.code == "STORAGE_UNAVAILABLE"
    down = SupabaseBlobStore(f"http://127.0.0.1:{closed_port()}", "k", "e", "p", timeout_s=2)
    with pytest.raises(BlobStoreUnavailableError):
        down.get(SHA)


@pytest.mark.parametrize(
    "url", ["http://project.supabase.co", "ftp://localhost", "https://", "project.supabase.co"]
)
def test_supabase_url_must_be_https(url: str) -> None:
    with pytest.raises(ValueError):
        SupabaseBlobStore(url, "k", "e", "p")


def test_supabase_needs_the_storage_account() -> None:
    with pytest.raises(ValueError):
        SupabaseBlobStore("https://project.supabase.co", "k", "e", "")


def test_the_deployment_selects_its_store() -> None:
    from jude_platform.blobs import blob_store_from_env

    supa = blob_store_from_env({
        "JUDE_BLOB_STORE": "supabase", "JUDE_SUPABASE_URL": "https://project.supabase.co",
        "JUDE_SUPABASE_PUBLISHABLE_KEY": "k", "JUDE_STORAGE_ACCOUNT_EMAIL": "e",
        "JUDE_STORAGE_ACCOUNT_PASSWORD": "p",
    })  # fmt: skip
    assert isinstance(supa, SupabaseBlobStore)
    assert isinstance(blob_store_from_env({"JUDE_STORAGE_URL": "http://s:9000"}), HttpBlobStore)
    with pytest.raises(ValueError):
        blob_store_from_env({"JUDE_BLOB_STORE": "s3"})
    with pytest.raises(KeyError):  # no default credentials
        blob_store_from_env({"JUDE_BLOB_STORE": "supabase"})
