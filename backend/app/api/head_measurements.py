"""
История измерений головы (логика — app/services/head_measurement.py).

POST /versions/{version_id}/measurements — рассчитать на сервере и сохранить
GET  /patients/{patient_id}/measurements — список измерений пациента (по времени)
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from supabase import Client

from app.core.auth import CurrentUser, get_current_user, get_user_db, require_clinic
from app.schemas.head_measurement import (
    HeadMeasurementList,
    HeadMeasurementRead,
    MeasurementRequest,
)
from app.services.audit import record_event
from app.services.head_measurement import (
    create_measurement_service,
    list_measurements_service,
)

# Два префикса — зарегистрированы оба в main.py
router_versions = APIRouter(
    prefix="/versions",
    tags=["head_measurements"],
    dependencies=[Depends(get_current_user)],
)
router_patients = APIRouter(
    prefix="/patients",
    tags=["head_measurements"],
    dependencies=[Depends(get_current_user)],
)


@router_versions.post(
    "/{version_id}/measurements",
    response_model=HeadMeasurementRead,
    status_code=status.HTTP_201_CREATED,
    summary="Рассчитать и сохранить измерение черепа по версии проекта",
)
def create_measurement(
    version_id: UUID,
    payload: MeasurementRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> HeadMeasurementRead:
    """Считает метрики по mesh и ориентирам версии и сохраняет их в историю пациента."""
    measurement = create_measurement_service(
        version_id, payload, require_clinic(user), db
    )
    record_event(user, "create", "measurement", measurement.id)
    return measurement


@router_patients.get(
    "/{patient_id}/measurements",
    response_model=HeadMeasurementList,
    summary="История измерений черепа пациента",
)
def list_measurements(
    patient_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
    limit: int = Query(default=50, ge=1, le=200, description="Размер страницы."),
    offset: int = Query(default=0, ge=0, description="Смещение от начала списка."),
) -> HeadMeasurementList:
    """Измерения пациента, новые сначала; используется для динамики CI и CVAI."""
    result = list_measurements_service(patient_id, limit, offset, db)
    record_event(user, "read", "measurement_history", patient_id)
    return result
