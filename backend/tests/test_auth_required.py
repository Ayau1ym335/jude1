"""
backend/tests/test_auth_required.py

SEC-01 (docs/audit/DATABASE_AND_SECURITY_AUDIT.md): каждый маршрут API,
кроме явного allow-list, должен отвечать 401 без токена.

Тест перебирает все операции из OpenAPI-схемы приложения, поэтому новый
незащищённый эндпоинт сразу роняет CI. (app.routes не подходит: FastAPI
≥ 0.13x оборачивает подключённые роутеры в _IncludedRouter.)
"""

import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app

PUBLIC_PATHS = {"/health"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

_PATH_PARAM = re.compile(r"\{[^}]+\}")


def _protected_routes() -> list[tuple[str, str]]:
    routes = []
    for path, operations in app.openapi()["paths"].items():
        if path in PUBLIC_PATHS:
            continue
        for method in sorted(operations):
            if method in HTTP_METHODS:
                routes.append((method.upper(), path))
    return routes


@pytest.fixture(scope="module")
def client():
    app.dependency_overrides.clear()
    return TestClient(app)


def test_route_list_is_not_empty():
    assert len(_protected_routes()) >= 26


@pytest.mark.parametrize("method,path", _protected_routes())
def test_route_requires_token(client, method, path):
    url = _PATH_PARAM.sub(str(uuid4()), path)
    resp = client.request(method, url, json={})
    assert resp.status_code == 401, (
        f"{method} {path} доступен без токена (HTTP {resp.status_code})"
    )


def test_health_is_public(client):
    assert client.get("/health").status_code == 200
