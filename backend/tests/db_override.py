"""
Подмена клиента Supabase пользователя (get_user_db) в тестах через TestClient.

Роутеры получают клиент с RLS через Depends(get_user_db), поэтому патчить
модульный get_supabase больше нельзя — подменяем зависимость FastAPI.
"""

from contextlib import contextmanager
from uuid import UUID

from app.core.auth import CurrentUser, get_current_user, get_user_db
from app.main import app

TEST_USER = CurrentUser(
    id=UUID("00000000-0000-0000-0000-000000000001"),
    email="doctor@clinic.com",
    role="technician",
    clinic_id=UUID("00000000-0000-0000-0000-0000000000c1"),
    access_token="test-token",
)


@contextmanager
def use_db(mock_db, user: CurrentUser = TEST_USER):
    """Подменяет текущего пользователя и его Supabase-клиент на время блока."""
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_user_db] = lambda: mock_db
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_user_db, None)
        app.dependency_overrides.pop(get_current_user, None)
