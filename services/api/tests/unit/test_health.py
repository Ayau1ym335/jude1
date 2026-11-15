"""API liveness endpoint (XC-FND-02)."""

import pytest
from fastapi.testclient import TestClient

from jude_api.main import create_app


@pytest.mark.req("NFR-07")
def test_health__returns_200() -> None:
    response = TestClient(create_app()).get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health__only_under_api_v1() -> None:
    assert TestClient(create_app()).get("/health").status_code == 404
