import logging
from pathlib import Path
from typing import Any

from app.core.clinical_defaults import (
    SCAN_MIN_FACES,
    SCAN_SANITY_MAX_MM,
    SCAN_SANITY_MIN_MM,
)
from app.services.mesh_loader import load_mesh
from app.services.units import detect_units

logger = logging.getLogger(__name__)

# Пороговые значения валидации 3D-скана
# Границы — в clinical_defaults (CLIN-05); имена сохранены для импортов.
MIN_MESH_FACES = SCAN_MIN_FACES
MIN_SCALE_MM = SCAN_SANITY_MIN_MM
MAX_SCALE_MM = SCAN_SANITY_MAX_MM


def validate_mesh(filepath: str | Path) -> dict[str, Any]:
    """
    Проверяет 3D-модель по ряду критериев качества:
    - валидность формата и парсинг
    - пустота геометрии
    - замкнутость (watertightness)
    - согласованность нормалей (winding consistency)
    - отсутствие несвязных компонентов (multiple components)
    - минимальное разрешение полигональной сетки
    - адекватность масштаба: сначала определяются единицы файла (м / см / мм),
      затем габарит проверяется ПОСЛЕ перевода в мм (GEO-05, решение Q6)

    Args:
        filepath: Путь к файлу с мешем.

    Returns:
        Словарь с результатами проверки:
        {
            "valid": bool,
            "errors": list[str],     # блокирующие ошибки
            "warnings": list[str],   # не блокируют, напр. UNITS_CONFIRMATION_REQUIRED
            "units": {"detected_units", "scale_to_mm", "max_extent_mm", "ambiguous"} | None
        }
    """
    errors: list[str] = []
    warnings: list[str] = []
    units_info: dict[str, Any] | None = None

    try:
        mesh = load_mesh(filepath)
    except Exception as exc:
        logger.warning("Не удалось загрузить меш для валидации (%s): %s", filepath, exc)
        return {
            "valid": False,
            "errors": ["INVALID_FORMAT"],
            "warnings": warnings,
            "units": units_info,
        }

    if mesh.is_empty:
        errors.append("EMPTY_MESH")
        return {
            "valid": False,
            "errors": errors,
            "warnings": warnings,
            "units": units_info,
        }

    if not mesh.is_watertight:
        errors.append("NOT_WATERTIGHT")

    if not mesh.is_winding_consistent:
        errors.append("INVALID_NORMALS")

    try:
        components = mesh.split()
        if len(components) > 1:
            errors.append("MULTIPLE_COMPONENTS")
    except Exception as exc:
        logger.warning("Ошибка при анализе компонент связности меша: %s", exc)

    if len(mesh.faces) < MIN_MESH_FACES:
        errors.append("LOW_RESOLUTION")

    try:
        units = detect_units(mesh)
        units_info = {
            "detected_units": units.detected_units.value,
            "scale_to_mm": units.scale_to_mm,
            "max_extent_mm": units.max_extent_mm,
            "ambiguous": units.ambiguous,
        }
        # Габарит в мм вне инженерных границ — скан непригоден в любых единицах.
        if units.max_extent_mm < MIN_SCALE_MM or units.max_extent_mm > MAX_SCALE_MM:
            errors.append("INVALID_SCALE")
        elif units.needs_confirmation:
            warnings.append("UNITS_CONFIRMATION_REQUIRED")
    except Exception as exc:
        logger.warning("Ошибка при определении единиц и масштаба: %s", exc)

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "units": units_info,
    }
