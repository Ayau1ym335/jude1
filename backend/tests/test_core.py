"""
backend/tests/test_core.py

BE-01 (docs/audit/BACKEND_AUDIT.md): единый объект настроек и иерархия
доменных исключений с глобальным обработчиком; сервисы не зависят от FastAPI.
SEC-09: CORS из настроек; любой localhost-порт — только в development.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from supabase_auth.errors import AuthApiError, AuthInvalidJwtError, AuthRetryableError

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnavailableError,
    UpstreamError,
    ValidationError,
    register_exception_handlers,
)

SERVICES = Path(__file__).resolve().parents[1] / "app" / "services"


# ─── Settings ─────────────────────────────────────────────────────────────────


def test_settings_from_env():
    s = Settings.from_env(
        {
            "SUPABASE_URL": "http://sb",
            "SUPABASE_ANON_KEY": "anon",
            "SUPABASE_SERVICE_ROLE_KEY": "svc",
            "CORS_ORIGINS": "https://app.example, https://staging.example",
            "ENVIRONMENT": "production",
        }
    )
    assert (s.supabase_url, s.supabase_anon_key, s.supabase_service_key) == (
        "http://sb",
        "anon",
        "svc",
    )
    assert s.cors_origins == ["https://app.example", "https://staging.example"]
    assert s.cors_origin_regex is None


def test_settings_legacy_key_names():
    s = Settings.from_env({"SUPABASE_KEY": "anon", "SUPABASE_SERVICE_KEY": "svc"})
    assert s.supabase_anon_key == "anon" and s.supabase_service_key == "svc"


def test_localhost_origins_only_in_development():
    dev = Settings.from_env({"ENVIRONMENT": "development"})
    assert dev.cors_origin_regex and "localhost" in dev.cors_origin_regex
    assert Settings.from_env({"ENVIRONMENT": "staging"}).cors_origin_regex is None


# ─── исключения ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "exc,code",
    [
        (NotFoundError("нет"), 404),
        (PermissionDeniedError("нельзя"), 403),
        (ValidationError("неверно"), 422),
        (ConflictError("занято"), 409),
        (UpstreamError("сбой"), 502),
    ],
)
def test_app_errors_map_to_http(exc, code):
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/boom")
    def boom():
        raise exc

    resp = TestClient(app).get("/boom")
    assert resp.status_code == code
    assert resp.json() == {"detail": exc.message}


def test_services_do_not_raise_http_exceptions():
    offenders = [
        p.name
        for p in SERVICES.rglob("*.py")
        if "raise HTTPException" in p.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"сервисы поднимают HTTPException: {offenders}"


def test_service_error_is_domain_error():
    from app.schemas.project import ProjectCreate
    from app.services.project import create_project_service
    from tests.fake_supabase import FakeDb

    patient, scan = str(uuid4()), str(uuid4())
    db = FakeDb(
        {
            "patients": [{"id": patient}],
            "scans": [
                {
                    "id": scan,
                    "patient_id": patient,
                    "file_url": "k",
                    "validation_status": "pending",
                }
            ],
        }
    )
    with pytest.raises(AppError) as exc:
        create_project_service(ProjectCreate(patient_id=patient, scan_id=scan), db=db)
    assert isinstance(exc.value, ConflictError)
    assert not isinstance(exc.value, HTTPException)


# ─── Авторизация: 401 только за отказ в токене (найдено e2e под нагрузкой) ───


def _auth_with(error: Exception):
    from fastapi.security import HTTPAuthorizationCredentials

    from app.core.auth import get_current_user

    client = MagicMock()
    client.auth.get_user.side_effect = error
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="token")
    with patch("app.core.auth.get_supabase", return_value=client):
        return get_current_user(creds)


@pytest.mark.parametrize(
    "error",
    [
        AuthApiError("invalid JWT", 401, "bad_jwt"),
        AuthApiError("user not found", 403, "user_not_found"),
        AuthInvalidJwtError("bad"),
    ],
)
def test_rejected_token_is_401(error):
    with pytest.raises(HTTPException) as exc:
        _auth_with(error)
    assert exc.value.status_code == 401


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
        AuthRetryableError("gateway timeout", 504),
        AuthApiError("internal", 500, None),
    ],
)
def test_auth_service_failure_is_503_not_logout(error):
    """Сбой GoTrue — не «токен недействителен»: фронтенд не должен разлогинивать."""
    with pytest.raises(UnavailableError):
        _auth_with(error)
