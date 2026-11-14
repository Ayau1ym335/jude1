"""
GET /me — профиль текущего пользователя (id, роль, клиника).

Фронтенд использует clinic_id, чтобы загружать файлы сканов в папку
своей клиники в бакете scan-files (clinics/<clinic_id>/…).
"""

from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.auth import CurrentUser, get_current_user

router = APIRouter(prefix="/me", tags=["me"], dependencies=[Depends(get_current_user)])


class MeRead(BaseModel):
    id: UUID
    email: str | None = None
    role: str | None = None
    clinic_id: UUID | None = None


@router.get("", response_model=MeRead)
def read_me(user: CurrentUser = Depends(get_current_user)) -> MeRead:
    """Текущий пользователь и его клиника (None — пользователь не привязан к клинике)."""
    return MeRead(
        id=user.id, email=user.email, role=user.role, clinic_id=user.clinic_id
    )
