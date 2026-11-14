"""
backend/app/services/units.py

Определение единиц скана и конвертация в миллиметры.

Проблема: разные сканеры сохраняют STL/OBJ/PLY в метрах, сантиметрах или мм.
Алгоритм: оцениваем bbox по любой оси → сопоставляем с клиническими диапазонами.

Правдоподобный диапазон (из clinical_defaults.py):
    SCAN_BBOX_MIN_MM = 70 мм
    SCAN_BBOX_MAX_MM = 220 мм

Алгоритм определения единиц
────────────────────────────
1. Берём максимальный размер bbox (extents = max - min по всем трём осям).
2. Если extents[max] < UNITS_M_THRESHOLD (по умолчанию 1.0):
       → скан скорее всего в метрах, scale = 1000
3. Если extents[max] < UNITS_CM_THRESHOLD (по умолчанию 30.0):
       → скан скорее всего в сантиметрах, scale = 10
4. Иначе → уже в мм, scale = 1

Критерий готовности:
    Скан в метрах распознаётся и конвертируется,
    асимметрия до и после конвертации совпадает.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

import numpy as np
import trimesh

from app.core.clinical_defaults import (
    SCAN_BBOX_MAX_MM,
    SCAN_BBOX_MIN_MM,
    UNITS_CM_THRESHOLD,
    UNITS_M_THRESHOLD,
)


# ─── Единицы ──────────────────────────────────────────────────────────────────


class ScanUnits(str, Enum):
    """Единицы, в которых записан скан."""

    MM = "mm"
    CM = "cm"
    M = "m"
    UNKNOWN = "unknown"


SCALE_FACTOR: dict[ScanUnits, float] = {
    ScanUnits.MM: 1.0,
    ScanUnits.CM: 10.0,
    ScanUnits.M: 1000.0,
    ScanUnits.UNKNOWN: 1.0,  # fallback — не трансформируем
}


# ─── Результат детекции ────────────────────────────────────────────────────────


@dataclass
class UnitDetectionResult:
    """Результат анализа единиц скана."""

    detected_units: ScanUnits
    """Определённые единицы (mm / cm / m / unknown)."""

    scale_to_mm: float
    """Коэффициент умножения для перевода в мм."""

    max_extent_raw: float
    """Максимальный размер bbox в исходных единицах."""

    plausible_in_mm: bool
    """True — после конвертации bbox попадает в клинически правдоподобный диапазон."""

    message: str
    """Человекочитаемое сообщение для подтверждения пользователем."""

    # Диапазон правдоподобия (для UI)
    bbox_min_mm: float = SCAN_BBOX_MIN_MM
    bbox_max_mm: float = SCAN_BBOX_MAX_MM

    ambiguous: bool = False
    """True — после перевода размер вне правдоподобного диапазона головы:
    подтверждение единиц пользователем обязательно (решение Q6)."""

    @property
    def max_extent_mm(self) -> float:
        """Максимальный габарит после перевода в мм."""
        return self.max_extent_raw * self.scale_to_mm

    @property
    def needs_confirmation(self) -> bool:
        """Единицы не мм или определены неоднозначно — нужен клик подтверждения."""
        return self.detected_units != ScanUnits.MM or self.ambiguous


# ─── Детекция единиц ──────────────────────────────────────────────────────────


def detect_units(mesh: trimesh.Trimesh) -> UnitDetectionResult:
    """
    Определяет единицы скана по максимальному размеру bbox.

    Пороги берутся из app.core.clinical_defaults:
        UNITS_M_THRESHOLD  = 1.0   (bbox < 1.0 → метры)
        UNITS_CM_THRESHOLD = 30.0  (bbox < 30  → сантиметры)

    Args:
        mesh: Загруженный trimesh.Trimesh в исходных единицах.

    Returns:
        UnitDetectionResult с определёнными единицами и scale_to_mm.
    """
    extents = mesh.extents  # [dx, dy, dz] в исходных единицах
    max_extent = float(np.max(extents))

    if max_extent < UNITS_M_THRESHOLD:
        units = ScanUnits.M
        scale = SCALE_FACTOR[ScanUnits.M]
        converted_mm = max_extent * scale
        msg = (
            f"Скан выглядит как записанный в **метрах** "
            f"(максимальный размер {max_extent:.4f} м ≈ {converted_mm:.1f} мм). "
            f"Будет выполнена конвертация × 1000."
        )
    elif max_extent < UNITS_CM_THRESHOLD:
        units = ScanUnits.CM
        scale = SCALE_FACTOR[ScanUnits.CM]
        converted_mm = max_extent * scale
        msg = (
            f"Скан выглядит как записанный в **сантиметрах** "
            f"(максимальный размер {max_extent:.2f} см ≈ {converted_mm:.1f} мм). "
            f"Будет выполнена конвертация × 10."
        )
    else:
        units = ScanUnits.MM
        scale = SCALE_FACTOR[ScanUnits.MM]
        converted_mm = max_extent
        msg = (
            f"Скан уже в **миллиметрах** "
            f"(максимальный размер {max_extent:.1f} мм). Конвертация не нужна."
        )

    plausible = SCAN_BBOX_MIN_MM <= converted_mm <= SCAN_BBOX_MAX_MM

    if not plausible:
        msg += (
            f" ⚠️ После конвертации размер {converted_mm:.1f} мм выходит "
            f"за клинически правдоподобный диапазон "
            f"[{SCAN_BBOX_MIN_MM}–{SCAN_BBOX_MAX_MM} мм]. "
            f"Проверьте скан вручную."
        )

    return UnitDetectionResult(
        detected_units=units,
        scale_to_mm=scale,
        max_extent_raw=max_extent,
        plausible_in_mm=plausible,
        message=msg,
        ambiguous=not plausible,
    )


# ─── Конвертация ───────────────────────────────────────────────────────────────


def convert_mesh_to_mm(
    mesh: trimesh.Trimesh,
    units: ScanUnits,
) -> trimesh.Trimesh:
    """
    Возвращает новый mesh, масштабированный в мм.

    Исходный mesh не изменяется (immutable pattern).
    Если units == MM — возвращает копию без масштабирования.

    Args:
        mesh:  Исходный trimesh.Trimesh в исходных единицах.
        units: Определённые единицы (ScanUnits).

    Returns:
        Новый trimesh.Trimesh с координатами в мм.
    """
    scale = SCALE_FACTOR[units]
    if scale == 1.0:
        # Единицы уже мм или неизвестны — возвращаем копию
        return trimesh.Trimesh(
            vertices=mesh.vertices.copy(),
            faces=mesh.faces.copy(),
            process=False,
        )

    new_vertices = mesh.vertices * scale
    return trimesh.Trimesh(
        vertices=new_vertices,
        faces=mesh.faces.copy(),
        process=False,
    )


def convert_landmarks_to_mm(
    landmarks: dict,
    units: ScanUnits,
) -> dict:
    """
    Масштабирует координаты анатомических ориентиров в мм.

    Args:
        landmarks: Словарь с ключами 'nasion', 'tragus_left', 'tragus_right',
                   каждый — list[float] [x, y, z] в исходных единицах.
        units:     Единицы, определённые для скана.

    Returns:
        Новый словарь с координатами в мм.
    """
    scale = SCALE_FACTOR[units]
    result = {}
    for key, val in landmarks.items():
        if isinstance(val, (list, tuple)) and len(val) == 3:
            result[key] = [float(c) * scale for c in val]
        else:
            result[key] = val
    return result


# ─── Полный цикл ──────────────────────────────────────────────────────────────


def detect_and_convert(
    mesh: trimesh.Trimesh,
    landmarks: Optional[dict] = None,
) -> tuple[UnitDetectionResult, trimesh.Trimesh, Optional[dict]]:
    """
    Удобная обёртка: детектирует единицы, конвертирует mesh и ориентиры.

    Args:
        mesh:      Исходный mesh в неизвестных единицах.
        landmarks: Опциональный словарь ориентиров (nasion, tragus_left, tragus_right).

    Returns:
        (result, mesh_mm, landmarks_mm)
        - result:       UnitDetectionResult
        - mesh_mm:      Новый mesh в мм
        - landmarks_mm: Ориентиры в мм (None если landmarks не переданы)
    """
    result = detect_units(mesh)
    mesh_mm = convert_mesh_to_mm(mesh, result.detected_units)
    landmarks_mm = (
        convert_landmarks_to_mm(landmarks, result.detected_units)
        if landmarks is not None
        else None
    )
    return result, mesh_mm, landmarks_mm
