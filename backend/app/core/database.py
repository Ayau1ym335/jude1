"""
backend/app/core/database.py

Supabase-клиенты — единственное место, где они создаются.

- get_supabase(): синглтон с service-role ключом. RLS НЕ действует.
  Только для инфраструктурных операций: проверка токена, worker, журнал
  аудита, файлы после проверки доступа через get_user_supabase().
- get_user_supabase(token): клиент с anon-ключом и JWT пользователя.
  Все запросы от имени пользователя идут через него — RLS ограничивает
  данные клиникой пользователя.
"""

from fastapi import HTTPException, status
from supabase import Client, ClientOptions, create_client

from app.core.config import get_settings

_client: Client | None = None


def get_supabase() -> Client:
    """Вернуть синглтон Supabase-клиента с service-role ключом (ленивая инициализация)."""
    global _client
    if _client is None:
        settings = get_settings()
        _client = create_client(settings.supabase_url, settings.supabase_service_key)
    return _client


def get_user_supabase(access_token: str) -> Client:
    """Клиент от имени пользователя: anon-ключ + его JWT, RLS включён."""
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    settings = get_settings()
    if not settings.supabase_anon_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Сервер не настроен: не задан SUPABASE_ANON_KEY.",
        )
    return create_client(
        settings.supabase_url,
        settings.supabase_anon_key,
        options=ClientOptions(
            headers={"Authorization": f"Bearer {access_token}"},
            auto_refresh_token=False,
            persist_session=False,
        ),
    )
