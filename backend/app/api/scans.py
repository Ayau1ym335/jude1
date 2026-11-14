"""
Сканы (логика — app/services/scan.py).

POST /scans        — регистрация метаданных скана (файл уже загружен в Storage)
                     и постановка проверки mesh в очередь jobs
GET  /scans/{id}   — получение метаданных и статуса валидации скана
"""

from uuid import UUID

from fastapi import APIRouter, Depends, status
from supabase import Client

from app.core.auth import CurrentUser, get_current_user, get_user_db, require_clinic
from app.schemas.scan import ScanCreate, ScanRead
from app.services.audit import record_event
from app.services.scan import create_scan_service, get_scan_service

router = APIRouter(
    prefix="/scans",
    tags=["scans"],
    dependencies=[Depends(get_current_user)],
)


@router.post("", response_model=ScanRead, status_code=status.HTTP_201_CREATED)
def create_scan(
    payload: ScanCreate,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> ScanRead:
    """Зарегистрировать скан. Файл должен лежать в папке клиники пользователя."""
    scan = create_scan_service(payload, user.id, require_clinic(user), db)
    record_event(user, "create", "scan", scan.id)
    return scan


@router.get("/{scan_id}", response_model=ScanRead)
def get_scan(
    scan_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> ScanRead:
    """Получить метаданные и статус валидации скана по id."""
    scan = get_scan_service(scan_id, db)
    record_event(user, "read", "scan", scan_id)
    return scan
