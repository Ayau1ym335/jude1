"""
CRUD роутер для Project (краниальные шлемы).

Правило Jude:
Эндпоинты в app/api/ только принимают запрос, вызывают сервис и возвращают ответ.
Вся бизнес-логика и доступ к БД находятся в app/services/project.py.
"""

from typing import List, Optional
from uuid import UUID

from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from supabase import Client

from app.core.auth import CurrentUser, get_current_user, get_user_db
from app.schemas.project import (
    ProjectCreate,
    ProjectList,
    ProjectRead,
    ProjectUpdate,
    ProjectVersionRead,
)
from app.schemas.zone import HeadZoneRead
from app.services.audit import record_event
from app.services.project import (
    create_initial_project_version_service,
    create_project_service,
    get_project_service,
    get_project_versions_service,
    list_projects_service,
    update_project_service,
)
from app.services.versioning import find_version_mesh_key, sign_mesh_url
from app.services.zones import get_zones_for_project, save_default_zones_for_project

router = APIRouter(
    prefix="/projects",
    tags=["projects"],
    dependencies=[Depends(get_current_user)],
)


@router.get("", response_model=ProjectList)
def list_projects(
    patient_id: Optional[UUID] = Query(
        default=None, description="Фильтр: вернуть только проекты указанного пациента."
    ),
    db: Client = Depends(get_user_db),
) -> ProjectList:
    """Список проектов, опционально отфильтрованных по patient_id."""
    return list_projects_service(patient_id=patient_id, db=db)


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> ProjectRead:
    """Создать проект краниального шлема (вместе с корневой версией — исходным сканом)."""
    project = create_project_service(payload=payload, db=db, author_id=user.id)
    record_event(user, "create", "project", project.id)
    return project


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(project_id: UUID, db: Client = Depends(get_user_db)) -> ProjectRead:
    """Получить проект по id."""
    return get_project_service(project_id=project_id, db=db)


@router.patch("/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: UUID, payload: ProjectUpdate, db: Client = Depends(get_user_db)
) -> ProjectRead:
    """Обновить проект (включая current_step и workflow_state)."""
    return update_project_service(project_id=project_id, payload=payload, db=db)


@router.get("/{project_id}/versions", response_model=List[ProjectVersionRead])
def get_project_versions(
    project_id: UUID, db: Client = Depends(get_user_db)
) -> List[ProjectVersionRead]:
    """Получить список версий проекта, отсортированных по дате создания."""
    return get_project_versions_service(project_id=project_id, db=db)


@router.post(
    "/{project_id}/versions",
    response_model=ProjectVersionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_initial_project_version(
    project_id: UUID, db: Client = Depends(get_user_db)
) -> ProjectVersionRead:
    """Вернуть корневую версию проекта (создать из исходного скана, если её нет)."""
    return create_initial_project_version_service(project_id=project_id, db=db)


MESH_URL_TTL_SEC = 600


class VersionMeshUrl(BaseModel):
    url: str
    expires_in: int
    file_format: str


@router.get("/{project_id}/versions/{version_id}/mesh", response_model=VersionMeshUrl)
def get_version_mesh_url(
    project_id: UUID,
    version_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
) -> VersionMeshUrl:
    """
    Подписанная ссылка на mesh версии для viewer (действует MESH_URL_TTL_SEC секунд).

    Версия ищется через клиент пользователя (RLS); ссылку подписывает service role,
    потому что производные mesh (processed/…) недоступны пользователям напрямую.
    """
    mesh_url = find_version_mesh_key(project_id, version_id, db)
    # Ссылка = выгрузка геометрии головы пациента: журналируем до выдачи.
    record_event(user, "download", "project_version", version_id)
    url = sign_mesh_url(mesh_url, MESH_URL_TTL_SEC)
    return VersionMeshUrl(
        url=url,
        expires_in=MESH_URL_TTL_SEC,
        file_format=PurePosixPath(mesh_url).suffix.lstrip(".").lower(),
    )


@router.get("/{project_id}/zones", response_model=List[HeadZoneRead])
def get_project_zones(
    project_id: UUID, db: Client = Depends(get_user_db)
) -> List[HeadZoneRead]:
    """Получить список зон головы для проекта."""
    return get_zones_for_project(project_id=project_id, db=db)


@router.post(
    "/{project_id}/zones/default",
    response_model=List[HeadZoneRead],
    status_code=status.HTTP_201_CREATED,
)
def init_project_default_zones(
    project_id: UUID, db: Client = Depends(get_user_db)
) -> List[HeadZoneRead]:
    """
    Инициализировать 6 зон головы по умолчанию для рабочей версии проекта.
    Без ориентиров — HTTP 422 (ValidationError, общий обработчик).
    """
    return save_default_zones_for_project(project_id=project_id, db=db)
