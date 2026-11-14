from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


# Типы линий обрезки краниального шлема (legacy-типы AFO удалены, решение Q12):
# - forehead: передний проём / лобный край
# - ear_cutout: вырезы под уши
# - lower_edge: нижний край шлема (затылочно-шейный срез)
# Строки, перенесённые миграцией из legacy-типов, помечены
# geometry_data.needs_regeneration = true.
LineType = Literal["forehead", "ear_cutout", "lower_edge"]


class TrimLineCreate(BaseModel):
    """Тело запроса на сохранение линии обрезки (POST /trim-lines)."""

    version_id: UUID = Field(
        ..., description="ID версии проекта, к которой привязана линия."
    )
    line_type: LineType = Field(
        ...,
        description=(
            "Тип линии: 'forehead' — лобный край, "
            "'ear_cutout' — вырез под ухо, "
            "'lower_edge' — нижний край шлема."
        ),
    )
    anchor_points: List[List[float]] = Field(
        ...,
        description="Опорные точки кривой в 3D-пространстве (список [x, y, z]).",
    )
    curve_points: List[List[float]] = Field(
        ...,
        description="Интерполированные точки кривой в 3D-пространстве (список [x, y, z]).",
    )


class TrimLineRead(BaseModel):
    """Ответ API при чтении линии обрезки."""

    id: UUID
    version_id: UUID
    line_type: LineType
    geometry_data: Dict[str, Any]
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True
