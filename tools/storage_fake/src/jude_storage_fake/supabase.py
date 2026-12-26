"""Supabase Storage fake for the IF-04 contract tests of ``SupabaseBlobStore`` (XC-FND-08).

It answers the way the real service answered in the X-07 probes (2026-12-22, Storage 1.112.1):
errors are HTTP 400 with the outcome in the JSON body (``statusCode``, ``error``, ``code``).
The storage account is held to the deployed policies: INSERT and SELECT only. An upsert, an
update, a move or a delete is refused, and an existing key answers ``KeyAlreadyExists``.

Surface (stdlib only, test use):
  POST /auth/v1/token?grant_type=password|refresh_token  -> session (access_token, expires_in)
  POST /storage/v1/object/<bucket>/<key>                  -> 200 | 400 KeyAlreadyExists
  GET  /storage/v1/object/authenticated/<bucket>/<key>    -> 200 bytes | 400 NoSuchKey
  GET  /storage/v1/object/info/authenticated/<bucket>/<key> -> 200 JSON | 400 NoSuchKey
  upsert, update (PUT), move, copy                        -> 400 AccessDenied (no policy)
  DELETE                                                  -> 400 NoSuchKey (row hidden)

``FakeSupabase`` exposes the state the tests steer: the issued tokens (``revoke()`` makes the
next call fail as an expired token would), the grant counts, and every storage request made.
"""

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
from typing import Any
import urllib.parse

BUCKETS = ("scans", "artifacts", "exports", "reports", "prescriptions")
OBJECT = "/storage/v1/object/"


@dataclass
class FakeSupabase:
    root: Path
    apikey: str
    email: str
    password: str
    expires_in: int = 3600
    tokens: set[str] = field(default_factory=set)
    refresh_tokens: set[str] = field(default_factory=set)
    grants: dict[str, int] = field(default_factory=lambda: {"password": 0, "refresh_token": 0})
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def revoke(self) -> None:
        """Every issued access token is refused from now on (as after expiry)."""
        with self.lock:
            self.tokens.clear()

    def path(self, bucket: str, key: str) -> Path:
        return self.root / bucket / key

    def issue(self) -> dict[str, Any]:
        token, refresh = secrets.token_hex(16), secrets.token_hex(16)
        self.tokens.add(token)
        self.refresh_tokens.add(refresh)
        return {"access_token": token, "refresh_token": refresh, "token_type": "bearer",
                "expires_in": self.expires_in}  # fmt: skip


def _error(status_code: str, error: str, code: str, message: str | None = None) -> bytes:
    return json.dumps({"statusCode": status_code, "error": error, "message": message or error,
                       "code": code}).encode()  # fmt: skip


def make_supabase_server(fake: FakeSupabase) -> ThreadingHTTPServer:
    fake.root.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: bytes = b"", ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> bytes:
            return self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))

        def _authorised(self) -> bool:
            if self.headers.get("apikey") != fake.apikey:
                self._reply(401, _error("401", "Invalid API key", "InvalidApiKey"))
                return False
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            with fake.lock:
                ok = token in fake.tokens
            if not ok:
                self._reply(400, _error("403", "Unauthorized", "AccessDenied",
                                        "Invalid Compact JWS"))  # fmt: skip
            return ok

        def _object(self, prefix: str) -> tuple[str, str] | None:
            rest = urllib.parse.unquote(self.path[len(prefix) :])
            bucket, _, key = rest.partition("/")
            if bucket not in BUCKETS:
                self._reply(400, _error("404", "Bucket not found", "NoSuchBucket"))
                return None
            return bucket, key

        def _record(self) -> None:
            with fake.lock:
                fake.requests.append((self.command, self.path, dict(self.headers.items())))

        def _denied(self) -> None:  # the storage account's policies: insert and select only
            self._reply(400, _error("403", "Unauthorized", "AccessDenied",
                                    "new row violates row-level security policy"))  # fmt: skip

        def do_POST(self) -> None:
            if self.path.startswith("/auth/v1/token"):
                self._token()
                return
            self._record()
            body = self._body()
            if not self.path.startswith(OBJECT):
                self._denied()
                return
            if not self._authorised():
                return
            if self.path.startswith((f"{OBJECT}move", f"{OBJECT}copy")) or (
                self.headers.get("x-upsert", "false") != "false"
            ):
                self._denied()
                return
            where = self._object(OBJECT)
            if where is None:
                return
            path = fake.path(*where)
            with fake.lock:
                if path.exists():
                    self._reply(400, _error("409", "Duplicate", "KeyAlreadyExists"))
                    return
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            self._reply(200, json.dumps({"Key": f"{where[0]}/{where[1]}"}).encode())

        def do_GET(self) -> None:
            self._record()
            if not self._authorised():
                return
            info = f"{OBJECT}info/authenticated/"
            prefix = info if self.path.startswith(info) else f"{OBJECT}authenticated/"
            if not self.path.startswith(prefix):
                self._denied()
                return
            where = self._object(prefix)
            if where is None:
                return
            path = fake.path(*where)
            if not path.is_file():
                self._reply(400, _error("404", "not_found", "NoSuchKey"))
                return
            if prefix == info:
                self._reply(200, json.dumps({"name": where[1], "bucket_id": where[0],
                                             "size": path.stat().st_size}).encode())  # fmt: skip
            else:
                self._reply(200, path.read_bytes(), "application/octet-stream")

        def do_PUT(self) -> None:  # update: no UPDATE policy
            self._record()
            self._body()
            if self._authorised():
                self._denied()

        def do_DELETE(self) -> None:  # no DELETE policy: row-level security hides the row
            self._record()
            self._body()
            if self._authorised():
                self._reply(400, _error("404", "not_found", "NoSuchKey", "Object not found"))

        def _token(self) -> None:
            grant = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(
                "grant_type", [""]
            )[0]
            body = json.loads(self._body() or b"{}")
            if self.headers.get("apikey") != fake.apikey:
                self._reply(401, _error("401", "Invalid API key", "InvalidApiKey"))
                return
            with fake.lock:
                if grant == "password" and (body.get("email"), body.get("password")) == (
                    fake.email, fake.password,
                ):  # fmt: skip
                    fake.grants["password"] += 1
                    self._reply(200, json.dumps(fake.issue()).encode())
                    return
                if grant == "refresh_token" and body.get("refresh_token") in fake.refresh_tokens:
                    fake.refresh_tokens.discard(body["refresh_token"])  # single use
                    fake.grants["refresh_token"] += 1
                    self._reply(200, json.dumps(fake.issue()).encode())
                    return
            self._reply(400, json.dumps({"error_code": "invalid_credentials"}).encode())

        def log_message(self, format: str, *args: object) -> None:
            return

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)
