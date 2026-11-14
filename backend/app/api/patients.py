"""
CRUD роутер для Patient.

Правило Jude:
Эндпоинты в app/api/ только принимают запрос, вызывают сервис и возвращают ответ.
Вся бизнес-логика и доступ к БД находятся в app/services/patient.py.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from supabase import Client

from app.core.auth import CurrentUser, get_current_user, get_user_db, require_clinic
from app.schemas.patient import PatientCreate, PatientList, PatientRead
from app.services.audit import record_event
from app.services.patient import (
    create_patient_service,
    get_patient_service,
    list_patients_service,
)

router = APIRouter(
    prefix="/patients",
    tags=["patients"],
    dependencies=[Depends(get_current_user)],
)


@router.post("", response_model=PatientRead, status_code=status.HTTP_201_CREATED)
def create_patient(
    payload: PatientCreate,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> PatientRead:
    """Создать карточку пациента-младенца в клинике текущего пользователя."""
    clinic_id = require_clinic(user)
    if payload.clinic_id is not None and payload.clinic_id != clinic_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нельзя создать пациента в чужой клинике.",
        )
    patient = create_patient_service(payload, clinic_id=clinic_id, db=db)
    record_event(user, "create", "patient", patient.id)
    return patient


@router.get("", response_model=PatientList)
def list_patients(
    user: CurrentUser = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100, description="Размер страницы."),
    offset: int = Query(default=0, ge=0, description="Смещение от начала списка."),
    db: Client = Depends(get_user_db),
) -> PatientList:
    """Список пациентов клиники с пагинацией и автоматическим расчётом возраста."""
    result = list_patients_service(limit=limit, offset=offset, db=db)
    record_event(user, "read", "patient_list", meta={"count": len(result.items)})
    return result


@router.get("/{patient_id}", response_model=PatientRead)
def get_patient(
    patient_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> PatientRead:
    """Получить карточку пациента по id."""
    patient = get_patient_service(patient_id, db=db)
    record_event(user, "read", "patient", patient_id)
    return patient
