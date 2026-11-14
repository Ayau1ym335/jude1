"""
Pydantic-схемы для истории измерений головы (head_measurements).

POST /versions/{id}/measurements — расчёт на сервере по версии проекта
GET  /patients/{id}/measurements — список измерений пациента по времени
"""

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.clinical_defaults import (
    DEFAULT_STEP_MM,
    DEFAULT_Z_MAX_MM,
    DEFAULT_Z_MIN_MM,
)


class HeadMeasurementRead(BaseModel):
    """Ответ API при чтении одного измерения."""

    id: UUID
    scan_id: UUID
    patient_id: UUID
    version_id: Optional[UUID] = Field(
        None,
        description="Версия проекта, по mesh и ориентирам которой выполнен расчёт.",
    )
    measured_at: datetime

    slice_z: Optional[float] = None
    width_mm: Optional[float] = None
    length_mm: Optional[float] = None
    cephalic_index: Optional[float] = None
    circumference_mm: Optional[float] = None

    diag_a_mm: Optional[float] = None
    diag_b_mm: Optional[float] = None
    cva_mm: Optional[float] = None
    cvai_percent: Optional[float] = None

    params: Optional[dict[str, Any]] = None
    algorithm_version: Optional[str] = None

    class Config:
        from_attributes = True


class HeadMeasurementList(BaseModel):
    """Список измерений пациента с метаданными пагинации."""

    items: list[HeadMeasurementRead]
    total: int
    limit: int
    offset: int


class MeasurementRequest(BaseModel):
    """
    Параметры расчёта. Числовые результаты присылать нельзя (extra="forbid"):
    измерение считает сервер по mesh и ориентирам версии (CLIN-02).
    """

    model_config = ConfigDict(extra="forbid")

    h_slice: float | None = Field(
        default=None, description="Высота среза (мм); None — авто (макс. периметр)."
    )
    z_min: float = DEFAULT_Z_MIN_MM
    z_max: float = DEFAULT_Z_MAX_MM
    step: float = Field(default=DEFAULT_STEP_MM, gt=0)
    # None — значение из протокола клиники (Q3)
    diag_angle_deg: float | None = None
    cvai_denominator: Literal["max", "min"] | None = None
