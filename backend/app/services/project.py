"""
Сервисный слой для работы с проектами краниальных шлемов (cranial helmets).

Правило архитектуры Jude:
Вся бизнес-логика и доступ к БД инкапсулированы в services.
Роутеры app/api/ только принимают запрос, вызывают сервис и возвращают ответ.
"""

from typing import Any, List, Optional
from uuid import UUID

from app.core.database import get_supabase
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    UpstreamError,
    ValidationError,
)
from app.schemas.project import (
    ProjectCreate,
    ProjectList,
    ProjectRead,
    ProjectUpdate,
    ProjectVersionRead,
)

TABLE = "projects"


def list_projects_service(
    patient_id: Optional[UUID] = None,
    db: Optional[Any] = None,
) -> ProjectList:
    """Список проектов, опционально отфильтрованных по patient_id."""
    supabase = db or get_supabase()

    try:
        query = supabase.table(TABLE).select(
            "*, scans(validation_status)", count="exact"
        )
        if patient_id is not None:
            query = query.eq("patient_id", str(patient_id))
        response = query.order("created_at", desc=True).execute()
    except Exception as exc:
        raise UpstreamError(str(exc))

    total = response.count if response.count is not None else len(response.data)
    items = []
    for row in response.data:
        scan_data = row.pop("scans", None)
        scan_status = (
            scan_data.get("validation_status") if isinstance(scan_data, dict) else None
        )
        project = ProjectRead(**row)
        project.scan_validation_status = scan_status
        items.append(project)
    return ProjectList(items=items, total=total, patient_id=patient_id)


def create_project_service(
    payload: ProjectCreate,
    db: Optional[Any] = None,
    author_id: Optional[UUID] = None,
) -> ProjectRead:
    """
    Создать проект краниального шлема на основе скана головы и карточки пациента.

    Проверяем, что скан действительно принадлежит указанному пациенту.
    По умолчанию product_type='cranial_helmet'.

    Вместе с проектом создаётся корневая версия — исходный скан (Q7). Если её
    создать не удалось, проект удаляется: проекта без версии не бывает (BL-04).
    """
    supabase = db or get_supabase()

    # 1. Проверяем существование пациента.
    patient_resp = (
        supabase.table("patients")
        .select("id")
        .eq("id", str(payload.patient_id))
        .maybe_single()
        .execute()
    )
    if patient_resp is None or patient_resp.data is None:
        raise NotFoundError(
            f"Пациент с id={payload.patient_id} не найден.",
        )

    # 2. Проверяем существование скана и принадлежность пациенту.
    scan_resp = (
        supabase.table("scans")
        .select("id, patient_id, file_url, validation_status")
        .eq("id", str(payload.scan_id))
        .maybe_single()
        .execute()
    )
    if scan_resp is None or scan_resp.data is None:
        raise NotFoundError(
            f"Скан с id={payload.scan_id} не найден.",
        )

    if scan_resp.data["patient_id"] != str(payload.patient_id):
        raise BadRequestError(
            "Указанный скан принадлежит другому пациенту.",
        )

    # Проект — только для провалидированного скана (BL-05).
    validation_status = scan_resp.data.get("validation_status")
    if validation_status == "invalid":
        raise ValidationError(
            "Скан не прошёл проверку — создать проект по нему нельзя.",
        )
    if validation_status != "valid":
        raise ConflictError(
            "Скан ещё проверяется. Создайте проект после завершения проверки.",
        )

    data = {
        "patient_id": str(payload.patient_id),
        "scan_id": str(payload.scan_id),
        "product_type": payload.product_type or "cranial_helmet",
        "status": "in_progress",
    }

    try:
        response = supabase.table(TABLE).insert(data).execute()
    except Exception as exc:
        raise UpstreamError(str(exc))

    if not response.data:
        raise UpstreamError(
            "Supabase вернул пустой ответ при создании проекта.",
        )

    project = ProjectRead(**response.data[0])
    try:
        _insert_root_version(
            supabase, project.id, scan_resp.data["file_url"], author_id=author_id
        )
    except Exception as exc:
        # Компенсация: удалить проект без версии. У пользователя нет политики
        # DELETE на projects, поэтому — service role (проект только что создан им).
        get_supabase().table(TABLE).delete().eq("id", str(project.id)).execute()
        raise UpstreamError(
            f"Не удалось создать первую версию проекта: {exc}",
        )
    return project


def _insert_root_version(
    db: Any, project_id: UUID, mesh_url: str, author_id: Optional[UUID] = None
) -> dict:
    """Вставляет корневую версию проекта (исходный скан, parent = NULL)."""
    data = {
        "project_id": str(project_id),
        "parent_version_id": None,
        "mesh_url": mesh_url,
        "author_type": "human",
    }
    if author_id is not None:
        data["author_id"] = str(author_id)
    response = db.table("project_versions").insert(data).execute()
    if not response.data:
        raise RuntimeError("Supabase вернул пустой ответ при создании версии.")
    return response.data[0]


def get_project_service(
    project_id: UUID,
    db: Optional[Any] = None,
) -> ProjectRead:
    """Получить проект по id."""
    supabase = db or get_supabase()

    try:
        response = (
            supabase.table(TABLE)
            .select("*")
            .eq("id", str(project_id))
            .maybe_single()
            .execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))

    if response is None or response.data is None:
        raise NotFoundError(
            f"Проект с id={project_id} не найден.",
        )

    return ProjectRead(**response.data)


def update_project_service(
    project_id: UUID,
    payload: ProjectUpdate,
    db: Optional[Any] = None,
) -> ProjectRead:
    """
    Обновить статус проекта. Шаг мастера и его состояние меняет только
    сервис workflow (BL-01).
    """
    supabase = db or get_supabase()

    update_data = {}
    if payload.status is not None:
        update_data["status"] = payload.status

    if not update_data:
        return get_project_service(project_id=project_id, db=supabase)

    try:
        response = (
            supabase.table(TABLE)
            .update(update_data)
            .eq("id", str(project_id))
            .execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))

    if not response.data:
        raise NotFoundError(
            f"Проект с id={project_id} не найден или недоступен для обновления.",
        )

    return ProjectRead(**response.data[0])


def get_project_versions_service(
    project_id: UUID,
    db: Optional[Any] = None,
) -> List[ProjectVersionRead]:
    """Получить список версий проекта, отсортированных по дате создания."""
    supabase = db or get_supabase()

    project_resp = (
        supabase.table(TABLE)
        .select("id")
        .eq("id", str(project_id))
        .maybe_single()
        .execute()
    )
    if project_resp is None or project_resp.data is None:
        raise NotFoundError(
            f"Проект с id={project_id} не найден.",
        )

    try:
        response = (
            supabase.table("project_versions")
            .select("*")
            .eq("project_id", str(project_id))
            .order("created_at", desc=False)
            .execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))

    return [ProjectVersionRead(**row) for row in response.data]


def create_initial_project_version_service(
    project_id: UUID,
    db: Optional[Any] = None,
) -> ProjectVersionRead:
    """
    Вернуть корневую версию проекта; создать её из исходного скана, если её нет.

    Идемпотентно: повторный вызов не плодит корневые версии.
    """
    supabase = db or get_supabase()

    existing = (
        supabase.table("project_versions")
        .select("*")
        .eq("project_id", str(project_id))
        .is_("parent_version_id", "null")
        .limit(1)
        .execute()
    )
    if existing is not None and existing.data:
        return ProjectVersionRead(**existing.data[0])

    proj_resp = (
        supabase.table(TABLE)
        .select("scan_id")
        .eq("id", str(project_id))
        .maybe_single()
        .execute()
    )
    if proj_resp is None or not proj_resp.data:
        raise NotFoundError(
            f"Проект с id={project_id} не найден.",
        )

    scan_id = proj_resp.data["scan_id"]

    scan_resp = (
        supabase.table("scans")
        .select("file_url")
        .eq("id", scan_id)
        .maybe_single()
        .execute()
    )
    if scan_resp is None or not scan_resp.data:
        raise NotFoundError(
            f"Скан с id={scan_id} не найден.",
        )

    try:
        row = _insert_root_version(supabase, project_id, scan_resp.data["file_url"])
    except Exception as exc:
        raise UpstreamError(str(exc))

    return ProjectVersionRead(**row)
