"""
backend/app/schemas/zone.py

Pydantic-схемы для анатомических и терапевтических зон головы (head_zones).
Зоны задаются параметрически в системе координат головы (углы и высота или центр и радиус),
что гарантирует независимость от разрешения и триангуляции сетки скана.
"""

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ZoneType = Literal["angular_sector", "cap", "center_radius"]


class ZoneDefinition(BaseModel):
    """
    Параметрическое определение области зоны в системе координат головы.
    """

    model_config = ConfigDict(extra="allow")

    # Для углового сектора / цилиндрической области (angular_sector):
    angle_min_deg: Optional[float] = Field(
        default=None,
        description="Минимальный угол сектора в градусах [-180, 180] от оси Y (носа).",
    )
    angle_max_deg: Optional[float] = Field(
        default=None,
        description="Максимальный угол сектора в градусах [-180, 180] от оси Y (носа).",
    )
    z_min: Optional[float] = Field(
        default=None,
        description="Нижняя граница по высоте Z в мм от плоскости козелков.",
    )
    z_max: Optional[float] = Field(
        default=None,
        description="Верхняя граница по высоте Z в мм (None для неограниченного верха).",
    )

    # Для сферической области (center_radius):
    center: Optional[list[float]] = Field(
        default=None,
        description="Координаты центра сферы [x, y, z] в мм в СК головы.",
    )
    radius: Optional[float] = Field(
        default=None,
        description="Радиус сферы в мм.",
    )

    # Привязка к системе координат головы (origin и R)
    frame: Optional[dict[str, Any]] = Field(
        default=None,
        description="Параметры СК головы: origin [x, y, z] и матрица R 3x3.",
    )

    # Метаданные для UI
    label: Optional[str] = Field(
        default=None,
        description="Человекочитаемое название зоны (например, 'Лоб').",
    )
    name_ru: Optional[str] = Field(
        default=None,
        description="Русское название зоны.",
    )


class HeadZoneBase(BaseModel):
    """Базовые поля зоны головы."""

    name: str = Field(
        ...,
        description="Идентификатор зоны (forehead, occiput_left, occiput_right, temple_left, temple_right, vertex).",
        examples=["forehead"],
    )
    type: str = Field(
        ...,
        description="Тип геометрического задания зоны: angular_sector, cap, center_radius.",
        examples=["angular_sector"],
    )
    definition: dict[str, Any] = Field(
        ...,
        description="JSON-параметры области зоны (углы, высоты, центр, радиус, СК).",
    )
    color: Optional[str] = Field(
        default=None,
        description="Цвет зоны в формате Hex (#RRGGBB) для 3D-визуализации.",
        examples=["#3B82F6"],
    )


class HeadZoneCreate(HeadZoneBase):
    """Схема создания зоны."""

    project_id: UUID = Field(..., description="ID проекта краниального шлема.")


class HeadZoneUpdate(BaseModel):
    """Схема обновления зоны."""

    name: Optional[str] = None
    type: Optional[str] = None
    definition: Optional[dict[str, Any]] = None
    color: Optional[str] = None


class HeadZoneRead(HeadZoneBase):
    """Схема чтения зоны из БД."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    version_id: Optional[UUID] = None
    created_at: datetime
