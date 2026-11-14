"""
Pydantic-схемы протокола клиники (clinics.settings.protocol).

Решения Q2, Q3, Q8: параметры расчёта и пороги задаёт клиника; по умолчанию
порогов классификации нет — интерфейс показывает только числа с пометкой
«не клинический вывод». Значения по умолчанию — из clinical_defaults и
требуют утверждения клиникой [КЛИНИКА].
"""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.clinical_defaults import (
    CORRECTION_MAX_ADD_MM,
    CORRECTION_MAX_REMOVE_MM,
    DEFAULT_CVAI_DENOMINATOR,
    DEFAULT_DIAG_ANGLE_DEG,
)


class CvaiThresholds(BaseModel):
    """Нижние границы степеней по CVAI, % (возрастают)."""

    mild: float = Field(gt=0)
    moderate: float = Field(gt=0)
    severe: float = Field(gt=0)

    @model_validator(mode="after")
    def ascending(self) -> "CvaiThresholds":
        if not (self.mild < self.moderate < self.severe):
            raise ValueError("Пороги CVAI должны возрастать: mild < moderate < severe.")
        return self


class CiThresholds(BaseModel):
    """Границы CI, %: ниже dolicho_max — долихо-, выше brachy_min — брахицефалия."""

    dolicho_max: float = Field(gt=0, lt=200)
    brachy_min: float = Field(gt=0, lt=200)

    @model_validator(mode="after")
    def ordered(self) -> "CiThresholds":
        if not self.dolicho_max < self.brachy_min:
            raise ValueError("Граница CI: dolicho_max должна быть меньше brachy_min.")
        return self


class ClinicProtocolUpdate(BaseModel):
    """Тело PUT /clinics/me/protocol — протокол целиком (отсутствующие поля — по умолчанию)."""

    model_config = ConfigDict(extra="forbid")

    cvai_denominator: Literal["max", "min"] = DEFAULT_CVAI_DENOMINATOR
    diag_angle_deg: Literal[30.0, 40.0] = DEFAULT_DIAG_ANGLE_DEG
    correction_max_add_mm: float = Field(default=CORRECTION_MAX_ADD_MM, gt=0, le=50)
    correction_max_remove_mm: float = Field(
        default=CORRECTION_MAX_REMOVE_MM, gt=0, le=50
    )
    cvai_thresholds: Optional[CvaiThresholds] = None
    ci_thresholds: Optional[CiThresholds] = None
    approved_by: Optional[str] = Field(
        default=None, description="Кто утвердил протокол в клинике (ФИО/должность)."
    )


class ClinicProtocol(ClinicProtocolUpdate):
    """Действующий протокол клиники."""

    model_config = ConfigDict(extra="ignore")

    version: int = Field(
        default=0, description="0 — протокол не настраивался (значения по умолчанию)."
    )
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
