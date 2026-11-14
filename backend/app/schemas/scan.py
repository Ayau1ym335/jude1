import re
from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

# Ключ объекта в бакете scan-files: clinics/<clinic_uuid>/<путь>.<stl|obj|ply>.
# Внешние URL запрещены: бэкенд скачивает только из Storage (SEC-04).
STORAGE_KEY_PATTERN = re.compile(
    r"^clinics/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+\.(?:stl|obj|ply)$",
    re.IGNORECASE,
)


def clinic_folder(clinic_id: UUID) -> str:
    """Префикс папки клиники в бакете scan-files."""
    return f"clinics/{clinic_id}/"


class ScanCreate(BaseModel):
    """
    Тело запроса на регистрацию метаданных скана (POST /scans).

    Для шлемов: скан головы выполняется напрямую (без гипсовых слепков),
    поэтому поле scan_source зафиксирует технологию съёмки для будущей аналитики.
    Сам файл к этому моменту уже загружен в Storage — этот эндпойнт
    только регистрирует метаданные и связывает файл с пациентом.
    """

    patient_id: UUID = Field(..., description="Пациент, которому принадлежит скан.")
    file_url: str = Field(
        ...,
        description="Ключ объекта в бакете scan-files: clinics/<clinic_id>/….<stl|obj|ply>.",
    )
    file_format: Literal["stl", "obj", "ply"] = Field(
        ..., description="Формат файла скана."
    )
    scan_source: Literal["patient_direct", "structured_light", "photogrammetry"] = (
        Field(
            default="patient_direct",
            description=(
                "Технология съёмки: 'patient_direct' — предварительный прямой скан, "
                "'structured_light' — структурированный свет, "
                "'photogrammetry' — фотограмметрия. "
                "Инверсия слепка не требуется — голову сканируют напрямую."
            ),
        )
    )

    @field_validator("file_url")
    @classmethod
    def check_storage_key(cls, v: str) -> str:
        if ".." in v or not STORAGE_KEY_PATTERN.match(v):
            raise ValueError(
                "file_url должен быть ключом объекта в Storage вида "
                "clinics/<clinic_id>/….stl|obj|ply; внешние URL не допускаются."
            )
        return v


class ValidationError(BaseModel):
    """Один элемент из структурированного списка ошибок валидации mesh."""

    type: str = Field(..., examples=["not_watertight", "multiple_components"])
    message: str = Field(..., examples=["Обнаружены дыры в поверхности скана"])


class ScanRead(BaseModel):
    """Ответ API при чтении скана (GET /scans/{id})."""

    id: UUID
    patient_id: UUID
    uploaded_by: Optional[UUID] = None
    file_url: str
    file_format: Literal["stl", "obj", "ply"]
    scan_source: (
        str  # Технология съёмки: patient_direct, structured_light, photogrammetry
    )
    uploaded_at: datetime
    validation_status: Literal["pending", "valid", "invalid"] = "pending"
    validation_errors: Optional[list[ValidationError]] = None
    preview_mesh_url: Optional[str] = None
    preview_face_count: Optional[int] = None

    class Config:
        from_attributes = True
