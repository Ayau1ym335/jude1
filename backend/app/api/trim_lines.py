"""
Линии обрезки краниального шлема (логика — app/services/trim_line.py).
"""

from uuid import UUID

from fastapi import APIRouter, Depends, status
from supabase import Client

from app.core.auth import get_current_user, get_user_db
from app.schemas.trim_line import TrimLineCreate, TrimLineRead
from app.services.trim_line import list_trim_lines_service, save_trim_line_service

router = APIRouter(
    prefix="/trim-lines",
    tags=["trim-lines"],
    dependencies=[Depends(get_current_user)],
)


@router.post("", response_model=TrimLineRead, status_code=status.HTTP_201_CREATED)
def save_trim_line(
    payload: TrimLineCreate, db: Client = Depends(get_user_db)
) -> TrimLineRead:
    """Сохранить линию обрезки (forehead, ear_cutout, lower_edge) версии проекта."""
    return save_trim_line_service(payload, db)


@router.get("/{version_id}", response_model=list[TrimLineRead])
def get_trim_lines(
    version_id: UUID, db: Client = Depends(get_user_db)
) -> list[TrimLineRead]:
    """Все линии обрезки версии (пустой список, если ещё не размечены)."""
    return list_trim_lines_service(version_id, db)
