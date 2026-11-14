from datetime import datetime
from typing import Any, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProjectCreate(BaseModel):
    """
    Тело запроса на создание проекта (POST /projects).

    Проект шлема создаётся на основе уже загруженного и провалидированного скана головы.
    """

    patient_id: UUID = Field(..., description="Пациент, для которого создаётся проект.")
    scan_id: UUID = Field(
        ..., description="Скан, на основе которого ведётся проектирование шлема."
    )
    product_type: str = Field(
        default="cranial_helmet",
        description="Тип продукта (на платформе — краниальные шлемы 'cranial_helmet').",
    )
    current_step: int = Field(
        default=1,
        ge=1,
        le=6,
        description="Текущий активный шаг мастера проектирования (1-6).",
    )
    workflow_state: Optional[dict] = Field(
        default_factory=dict,
        description="Промежуточный прогресс мастера проектирования шлема.",
    )


class ProjectUpdate(BaseModel):
    """
    Тело запроса на обновление проекта (PATCH /projects/{id}).

    Шаг мастера и признаки готовности клиент не меняет: шаг сохраняет
    POST /projects/{id}/workflow/check-step, факты — серверные операции (BL-01).
    Лишние поля (current_step, workflow_state) отклоняются с HTTP 422.
    """

    model_config = ConfigDict(extra="forbid")

    status: Optional[Literal["in_progress", "exported", "manufactured"]] = Field(
        default=None,
        description="Статус жизненного цикла проекта.",
    )


class ProjectRead(BaseModel):
    """Ответ API при чтении проекта (GET /projects/{id})."""

    id: UUID
    patient_id: UUID
    scan_id: UUID
    product_type: str = "cranial_helmet"
    current_step: int = Field(
        default=1,
        ge=1,
        le=6,
        description="Текущий сохранённый шаг моделирования шлема.",
    )
    workflow_state: Optional[dict] = Field(
        default_factory=dict,
        description="Данные состояния шагов мастера.",
    )
    created_at: datetime
    status: Literal["in_progress", "exported", "manufactured"] = "in_progress"
    # Пополняется при list_projects через join со таблицей scans:
    scan_validation_status: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def fill_defaults(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if data.get("product_type") is None:
                data["product_type"] = "cranial_helmet"
            if data.get("current_step") is None:
                data["current_step"] = 1
        return data


class ProjectList(BaseModel):
    """Ответ API при получении списка проектов (GET /projects)."""

    items: List[ProjectRead]
    total: int
    patient_id: Optional[UUID] = None


class ProjectVersionRead(BaseModel):
    """Краткое представление версии проекта (для TrimLinesPanel)."""

    id: UUID
    project_id: UUID
    parent_version_id: Optional[UUID] = None
    mesh_url: str
    author_type: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
