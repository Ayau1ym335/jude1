"""The CI smoke check passes on a healthy stack and fails on a seeded fault (XC-FND-02, DoD-C)."""

import importlib.util
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev" / "smoke.py"


def load_smoke() -> ModuleType:
    spec = importlib.util.spec_from_file_location("smoke", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def serve(failing_path: str | None) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(500 if self.path == failing_path else 200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def smoke() -> Iterator[ModuleType]:
    yield load_smoke()


@pytest.mark.req("VER-20")
def test_smoke__passes_when_all_endpoints_healthy(smoke: ModuleType) -> None:
    server, url = serve(failing_path=None)
    try:
        assert smoke.main(["--base-url", url]) == 0
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.req("VER-20")
@pytest.mark.parametrize("path", ["/healthz", "/api/v1/health", "/"])
def test_smoke__fails_on_seeded_unhealthy_endpoint(smoke: ModuleType, path: str) -> None:
    server, url = serve(failing_path=path)
    try:
        assert smoke.main(["--base-url", url]) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_smoke__fails_when_stack_unreachable(smoke: ModuleType) -> None:
    server, url = serve(failing_path=None)
    server.shutdown()
    server.server_close()
    assert smoke.main(["--base-url", url, "--timeout", "1"]) == 1
