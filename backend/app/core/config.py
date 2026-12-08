"""
backend/app/core/config.py

Настройки приложения — один типизированный объект (BE-01).

Значения берутся из окружения; локально — из backend/.env.local (если есть)
или .env. Используйте get_settings(); значения не дублируйте в модулях.

Реализовано на pydantic.BaseModel: пакет pydantic-settings недоступен в
окружении разработки. Переход на BaseSettings — смена базового класса.
"""

import os
from functools import lru_cache
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent.parent
_dotenv = BASE_DIR / ".env.local"
if _dotenv.exists():
    load_dotenv(dotenv_path=_dotenv)
else:
    load_dotenv()

# Любой порт localhost — только в окружении разработки (SEC-09).
LOCALHOST_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$"


class Settings(BaseModel):
    environment: str = "development"
    supabase_url: str = ""
    # Публичный anon-ключ: вместе с JWT пользователя даёт клиент с RLS.
    supabase_anon_key: str = ""
    # Service role: только инфраструктурные операции backend и worker.
    supabase_service_key: str = ""
    cors_origins: list[str] = Field(default_factory=list)
    geodesic_timeout_sec: float = 25.0
    # Обход геометрических проверок скана — только для разработки.
    skip_scan_validation: bool = False
    # Запускать цикл worker'а в потоке процесса API (хостинг без отдельного
    # фонового сервиса, например бесплатный Render). По умолчанию — нет.
    run_worker_in_process: bool = False

    @property
    def cors_origin_regex(self) -> str | None:
        return LOCALHOST_ORIGIN_REGEX if self.environment == "development" else None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        """Строит настройки из переменных окружения (поддерживаются старые имена)."""

        def first(*names: str, default: str = "") -> str:
            for name in names:
                if env.get(name):
                    return env[name]
            return default

        origins = first("CORS_ORIGINS")
        environment = first("ENVIRONMENT", default="development").lower()
        skip = first("SKIP_SCAN_VALIDATION").lower() in ("1", "true", "yes")
        return cls(
            environment=environment,
            # Только при ENVIRONMENT=development: в staging/production игнорируется.
            skip_scan_validation=skip and environment == "development",
            supabase_url=first("SUPABASE_URL"),
            supabase_anon_key=first("SUPABASE_ANON_KEY", "SUPABASE_KEY"),
            supabase_service_key=first(
                "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SERVICE_KEY"
            ),
            cors_origins=[o.strip() for o in origins.split(",") if o.strip()],
            geodesic_timeout_sec=float(first("GEODESIC_TIMEOUT_SEC", default="25")),
            run_worker_in_process=first("RUN_WORKER_IN_PROCESS").lower()
            in ("1", "true", "yes"),
        )


@lru_cache
def get_settings() -> Settings:
    """Настройки процесса (кэшируются; в тестах — get_settings.cache_clear())."""
    return Settings.from_env(os.environ)
