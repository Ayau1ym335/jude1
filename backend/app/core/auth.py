"""
backend/app/core/auth.py

JWT-авторизация для FastAPI через Supabase access token.

get_current_user — подключается на уровне каждого APIRouter (SEC-01).
get_user_db      — клиент Supabase от имени пользователя (RLS, SEC-02).
"""

from typing import Callable
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from supabase import Client
from supabase_auth.errors import AuthApiError, AuthInvalidJwtError

from app.core.database import get_supabase, get_user_supabase
from app.core.exceptions import UnavailableError

_bearer = HTTPBearer(auto_error=False)


class CurrentUser(BaseModel):
    id: UUID
    email: str | None = None
    role: str | None = None
    clinic_id: UUID | None = None
    # Токен нужен только для построения клиента с RLS; не попадает в ответы и логи.
    access_token: str | None = Field(default=None, repr=False, exclude=True)


def _load_user_profile(user_id: UUID) -> dict:
    db = get_supabase()
    response = (
        db.table("user_profiles")
        .select("role, clinic_id")
        .eq("user_id", str(user_id))
        .maybe_single()
        .execute()
    )
    if response is None or response.data is None:
        return {}
    return response.data


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    token = credentials.credentials
    db = get_supabase()

    try:
        user_response = db.auth.get_user(token)
    except (AuthApiError, AuthInvalidJwtError) as exc:
        # GoTrue ответил: токен отклонён (4xx). 5xx — сбой сервиса, не токена.
        if isinstance(exc, AuthApiError) and exc.status >= 500:
            raise UnavailableError("Сервис авторизации недоступен. Повторите позже.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )
    except Exception:
        # Сеть/таймаут: 401 разлогинил бы пользователя из-за сбоя инфраструктуры.
        raise UnavailableError("Сервис авторизации недоступен. Повторите позже.")

    if user_response is None or user_response.user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    user_id = UUID(user_response.user.id)
    profile = _load_user_profile(user_id)

    return CurrentUser(
        id=user_id,
        email=user_response.user.email,
        role=profile.get("role"),
        clinic_id=profile.get("clinic_id"),
        access_token=token,
    )


def get_user_db(user: CurrentUser = Depends(get_current_user)) -> Client:
    """Supabase-клиент с JWT текущего пользователя — запросы ограничены RLS."""
    return get_user_supabase(user.access_token or "")


def require_clinic(user: CurrentUser) -> UUID:
    """clinic_id пользователя; 403, если пользователь не привязан к клинике."""
    if user.clinic_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Пользователь не привязан к клинике. Обратитесь к администратору клиники.",
        )
    return user.clinic_id


def require_role(required: str) -> Callable[..., CurrentUser]:
    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role != required:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return user

    return checker
