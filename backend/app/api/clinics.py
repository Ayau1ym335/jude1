"""
Протокол клиники (DB-12, решения Q1–Q3, Q8).

GET /clinics/me/protocol — действующий протокол клиники пользователя
PUT /clinics/me/protocol — заменить протокол (только clinic_admin)
"""

from fastapi import APIRouter, Depends
from supabase import Client

from app.core.auth import (
    CurrentUser,
    get_current_user,
    get_user_db,
    require_clinic,
    require_role,
)
from app.schemas.clinic import ClinicProtocol, ClinicProtocolUpdate
from app.services.clinic_protocol import get_protocol, update_protocol

router = APIRouter(
    prefix="/clinics",
    tags=["clinics"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/me/protocol", response_model=ClinicProtocol)
def read_protocol(
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> ClinicProtocol:
    """Параметры расчёта и пороги клиники; порогов нет — классификация не показывается."""
    return get_protocol(db, require_clinic(user))


@router.put("/me/protocol", response_model=ClinicProtocol)
def replace_protocol(
    payload: ClinicProtocolUpdate,
    user: CurrentUser = Depends(require_role("clinic_admin")),
    db: Client = Depends(get_user_db),
) -> ClinicProtocol:
    """Заменить протокол целиком; версия увеличивается."""
    return update_protocol(db, require_clinic(user), payload, user.id)
