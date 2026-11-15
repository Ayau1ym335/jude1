"""Worker liveness endpoint (XC-FND-02)."""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest

from jude_worker.health import make_server


@pytest.fixture
def base_url() -> Iterator[str]:
    server = make_server("127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.mark.req("NFR-07")
def test_healthz__returns_200(base_url: str) -> None:
    with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as response:
        assert response.status == 200
        payload = json.load(response)
    assert payload["status"] == "ok"
    assert payload["kernel_version"]


def test_unknown_path__returns_404(base_url: str) -> None:
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(f"{base_url}/other", timeout=5)
    assert error.value.code == 404
