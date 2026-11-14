"""
Анатомические ориентиры головы (логика — app/services/landmark.py).

Ориентиры принадлежат версии проекта (снимок версии, решение Q7, DB-13):
PUT  /versions/{version_id}/landmarks  — сохранить (upsert) метки версии
GET  /versions/{version_id}/landmarks  — получить метки версии

Унаследованные записи уровня скана (до перехода на версии) доступны только
для чтения:
GET  /scans/{scan_id}/landmarks
"""

from uuid import UUID

from fastapi import APIRouter, Depends
from supabase import Client

from app.core.auth import get_current_user, get_user_db
from app.schemas.landmark import LandmarkRead, LandmarkUpsert
from app.services.landmark import (
    get_scan_landmarks_service,
    get_version_landmarks_service,
    upsert_version_landmarks_service,
)

router = APIRouter(
    prefix="/scans",
    tags=["landmarks"],
    dependencies=[Depends(get_current_user)],
)
router_versions = APIRouter(
    prefix="/versions",
    tags=["landmarks"],
    dependencies=[Depends(get_current_user)],
)


@router_versions.put(
    "/{version_id}/landmarks",
    response_model=LandmarkRead,
    summary="Сохранить анатомические ориентиры версии проекта (upsert)",
)
def upsert_version_landmarks(
    version_id: UUID,
    payload: LandmarkUpsert,
    db: Client = Depends(get_user_db),
) -> LandmarkRead:
    """
    Сохраняет или обновляет анатомические ориентиры версии проекта.

    Три точки обязательны:
    - **nasion** — насион (кончик носа / точка переносицы)
    - **tragus_left** — козелок левого уха
    - **tragus_right** — козелок правого уха

    Координаты — конечные числа [x, y, z] в системе координат файла mesh версии.
    На версию приходится одна запись (UNIQUE version_id): повторный вызов обновляет её.
    """
    return upsert_version_landmarks_service(version_id, payload, db)


@router_versions.get(
    "/{version_id}/landmarks",
    response_model=LandmarkRead,
    summary="Получить анатомические ориентиры версии проекта",
)
def get_version_landmarks(
    version_id: UUID, db: Client = Depends(get_user_db)
) -> LandmarkRead:
    """HTTP 404, если версия недоступна или метки ещё не расставлены."""
    return get_version_landmarks_service(version_id, db)


@router.get(
    "/{scan_id}/landmarks",
    response_model=LandmarkRead,
    summary="Унаследованные ориентиры уровня скана (только чтение)",
)
def get_landmarks(scan_id: UUID, db: Client = Depends(get_user_db)) -> LandmarkRead:
    """
    Ориентиры, сохранённые до перехода на версии (version_id IS NULL).
    Новые метки сохраняются через PUT /versions/{version_id}/landmarks.
    HTTP 404 если скан не существует или таких меток нет.
    """
    return get_scan_landmarks_service(scan_id, db)
