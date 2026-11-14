"""
backend/app/core/exceptions.py

Доменные исключения Jude (BE-01). Сервисы поднимают их, а не
fastapi.HTTPException; HTTP-статус задаёт глобальный обработчик
(register_exception_handlers в app/main.py).

PermissionDeniedError назван так, чтобы не перекрывать встроенный
PermissionError Python.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class AppError(Exception):
    """Базовое исключение приложения. message — текст для пользователя."""

    status_code: int = 500

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class BadRequestError(AppError):
    """Некорректный запрос (например, скан другого пациента)."""

    status_code = 400


class NotFoundError(AppError):
    """Ресурс не найден (или недоступен по RLS)."""

    status_code = 404


class PermissionDeniedError(AppError):
    """Действие запрещено пользователю."""

    status_code = 403


class ValidationError(AppError):
    """Ошибка валидации данных или геометрии."""

    status_code = 422


class ConflictError(AppError):
    """Состояние ресурса не допускает действие (дубликат, не завершена проверка)."""

    status_code = 409


class UpstreamError(AppError):
    """Сбой внешней системы (Supabase, Storage)."""

    status_code = 502


class UnavailableError(AppError):
    """Обязательный сервис временно недоступен (например, журнал аудита)."""

    status_code = 503


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.message}
        )
