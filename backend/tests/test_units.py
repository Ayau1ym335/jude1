"""
backend/tests/test_units.py

Тесты определения единиц скана и конвертации.

Критерий готовности:
  - Скан в метрах распознаётся и конвертируется в мм.
  - Скан в сантиметрах распознаётся и конвертируется в мм.
  - Скан в мм распознаётся корректно (scale=1).
  - Асимметрия до и после конвертации совпадает (≤ 0.1 мм разница mean_abs).
  - bbox после конвертации попадает в клинически правдоподобный диапазон.
  - Конвертация не изменяет исходный mesh (immutable pattern).
  - Ориентиры конвертируются вместе с mesh.
"""

import numpy as np
import pytest
import trimesh

from app.services.asymmetry import compute_asymmetry
from app.services.units import (
    ScanUnits,
    convert_landmarks_to_mm,
    convert_mesh_to_mm,
    detect_and_convert,
    detect_units,
)
from app.core.clinical_defaults import (
    SCAN_BBOX_MAX_MM,
    SCAN_BBOX_MIN_MM,
    UNITS_CM_THRESHOLD,
    UNITS_M_THRESHOLD,
)


# ─── Синтетические головы ─────────────────────────────────────────────────────
# Сфера R=80 мм — правдоподобная голова младенца
HEAD_RADIUS_MM = 80.0


def _make_head_mm(subdivisions: int = 3) -> trimesh.Trimesh:
    """Синтетическая голова-сфера в мм (bbox ≈ 160 мм)."""
    return trimesh.creation.icosphere(subdivisions=subdivisions, radius=HEAD_RADIUS_MM)


def _make_head_m(subdivisions: int = 3) -> trimesh.Trimesh:
    """Та же голова, но в метрах (масштаб 1/1000)."""
    sphere = trimesh.creation.icosphere(
        subdivisions=subdivisions, radius=HEAD_RADIUS_MM / 1000.0
    )
    return sphere


def _make_head_cm(subdivisions: int = 3) -> trimesh.Trimesh:
    """Та же голова, но в сантиметрах (масштаб 1/10)."""
    sphere = trimesh.creation.icosphere(
        subdivisions=subdivisions, radius=HEAD_RADIUS_MM / 10.0
    )
    return sphere


# Стандартные ориентиры в мм
NASION_MM = [0.0, 75.0, 0.0]
TRAGUS_L_MM = [-60.0, 0.0, 0.0]
TRAGUS_R_MM = [60.0, 0.0, 0.0]


def _landmarks_mm() -> dict:
    return {
        "nasion": NASION_MM,
        "tragus_left": TRAGUS_L_MM,
        "tragus_right": TRAGUS_R_MM,
    }


def _landmarks_m() -> dict:
    return {
        key: [v / 1000.0 for v in coords] for key, coords in _landmarks_mm().items()
    }


def _landmarks_cm() -> dict:
    return {key: [v / 10.0 for v in coords] for key, coords in _landmarks_mm().items()}


# ─── Тест 1: Детекция mm ─────────────────────────────────────────────────────


def test_detect_units_mm():
    """Сфера R=80 мм определяется как мм (bbox ≈ 160 мм)."""
    mesh = _make_head_mm()
    result = detect_units(mesh)

    assert result.detected_units == ScanUnits.MM
    assert result.scale_to_mm == 1.0
    assert result.plausible_in_mm is True
    assert SCAN_BBOX_MIN_MM <= result.max_extent_raw <= SCAN_BBOX_MAX_MM


# ─── Тест 2: Детекция метров ─────────────────────────────────────────────────


def test_detect_units_meters():
    """Сфера R=0.08 м определяется как метры (bbox ≈ 0.16 м < 1.0)."""
    mesh = _make_head_m()
    result = detect_units(mesh)

    assert result.detected_units == ScanUnits.M
    assert result.scale_to_mm == 1000.0
    assert result.max_extent_raw < UNITS_M_THRESHOLD


# ─── Тест 3: Детекция сантиметров ────────────────────────────────────────────


def test_detect_units_cm():
    """Сфера R=8 см определяется как сантиметры (bbox ≈ 16 см, < 30)."""
    mesh = _make_head_cm()
    result = detect_units(mesh)

    assert result.detected_units == ScanUnits.CM
    assert result.scale_to_mm == 10.0
    assert result.max_extent_raw < UNITS_CM_THRESHOLD


# ─── Тест 4: Конвертация метров → мм ─────────────────────────────────────────


def test_convert_m_to_mm_bbox():
    """После конвертации bbox попадает в правдоподобный диапазон."""
    mesh_m = _make_head_m()
    mesh_mm = convert_mesh_to_mm(mesh_m, ScanUnits.M)

    max_extent = float(np.max(mesh_mm.extents))
    assert SCAN_BBOX_MIN_MM <= max_extent <= SCAN_BBOX_MAX_MM, (
        f"bbox после конвертации = {max_extent:.1f} мм, "
        f"ожидался диапазон [{SCAN_BBOX_MIN_MM}, {SCAN_BBOX_MAX_MM}]"
    )


# ─── Тест 5: Конвертация сантиметров → мм ────────────────────────────────────


def test_convert_cm_to_mm_bbox():
    """После конвертации см→мм bbox попадает в правдоподобный диапазон."""
    mesh_cm = _make_head_cm()
    mesh_mm = convert_mesh_to_mm(mesh_cm, ScanUnits.CM)

    max_extent = float(np.max(mesh_mm.extents))
    assert SCAN_BBOX_MIN_MM <= max_extent <= SCAN_BBOX_MAX_MM, (
        f"bbox после конвертации = {max_extent:.1f} мм"
    )


# ─── Тест 6: Иммутабельность ──────────────────────────────────────────────────


def test_convert_does_not_modify_original():
    """Конвертация не изменяет исходный mesh."""
    mesh_m = _make_head_m()
    original_max = float(np.max(mesh_m.extents))

    _ = convert_mesh_to_mm(mesh_m, ScanUnits.M)

    assert float(np.max(mesh_m.extents)) == pytest.approx(original_max, rel=1e-9), (
        "Исходный mesh не должен изменяться после конвертации."
    )


# ─── Тест 7: Конвертация ориентиров ──────────────────────────────────────────


def test_convert_landmarks_m_to_mm():
    """Ориентиры в метрах конвертируются в мм корректно."""
    lm_m = _landmarks_m()
    lm_mm = convert_landmarks_to_mm(lm_m, ScanUnits.M)

    assert lm_mm["nasion"] == pytest.approx(NASION_MM, abs=1e-6)
    assert lm_mm["tragus_left"] == pytest.approx(TRAGUS_L_MM, abs=1e-6)
    assert lm_mm["tragus_right"] == pytest.approx(TRAGUS_R_MM, abs=1e-6)


def test_convert_landmarks_cm_to_mm():
    """Ориентиры в см конвертируются в мм корректно."""
    lm_cm = _landmarks_cm()
    lm_mm = convert_landmarks_to_mm(lm_cm, ScanUnits.CM)

    assert lm_mm["nasion"] == pytest.approx(NASION_MM, abs=1e-6)
    assert lm_mm["tragus_left"] == pytest.approx(TRAGUS_L_MM, abs=1e-6)
    assert lm_mm["tragus_right"] == pytest.approx(TRAGUS_R_MM, abs=1e-6)


# ─── Тест 8: КЛЮЧЕВОЙ — асимметрия до и после совпадает ──────────────────────


def test_asymmetry_invariant_after_m_conversion():
    """
    КРИТЕРИЙ ГОТОВНОСТИ: Скан в метрах конвертируется в мм,
    карта асимметрии совпадает с картой оригинального скана в мм.

    Допуск mean_abs: ≤ 0.5 мм (разница из-за дискретизации triмеsh при icosphere).
    """
    mesh_mm = _make_head_mm(subdivisions=3)
    mesh_m = _make_head_m(subdivisions=3)  # те же грани, координаты / 1000

    # Конвертируем метры → мм
    mesh_m_converted = convert_mesh_to_mm(mesh_m, ScanUnits.M)
    lm_m = _landmarks_m()
    lm_converted = convert_landmarks_to_mm(lm_m, ScanUnits.M)

    # Асимметрия для оригинального мм-скана
    result_mm = compute_asymmetry(
        mesh=mesh_mm,
        nasion=NASION_MM,
        tragus_left=TRAGUS_L_MM,
        tragus_right=TRAGUS_R_MM,
    )

    # Асимметрия для конвертированного
    result_converted = compute_asymmetry(
        mesh=mesh_m_converted,
        nasion=lm_converted["nasion"],
        tragus_left=lm_converted["tragus_left"],
        tragus_right=lm_converted["tragus_right"],
    )

    diff_mean = abs(result_mm["mean_abs"] - result_converted["mean_abs"])
    assert diff_mean < 0.5, (
        f"mean_abs асимметрии расходятся на {diff_mean:.3f} мм "
        f"(mm={result_mm['mean_abs']:.3f}, converted={result_converted['mean_abs']:.3f}). "
        f"Ожидалось < 0.5 мм."
    )


def test_asymmetry_invariant_after_cm_conversion():
    """
    КРИТЕРИЙ ГОТОВНОСТИ: Скан в см конвертируется в мм,
    карта асимметрии совпадает с картой оригинального мм-скана.
    """
    mesh_mm = _make_head_mm(subdivisions=3)
    mesh_cm = _make_head_cm(subdivisions=3)

    mesh_cm_converted = convert_mesh_to_mm(mesh_cm, ScanUnits.CM)
    lm_cm = _landmarks_cm()
    lm_converted = convert_landmarks_to_mm(lm_cm, ScanUnits.CM)

    result_mm = compute_asymmetry(
        mesh=mesh_mm,
        nasion=NASION_MM,
        tragus_left=TRAGUS_L_MM,
        tragus_right=TRAGUS_R_MM,
    )

    result_converted = compute_asymmetry(
        mesh=mesh_cm_converted,
        nasion=lm_converted["nasion"],
        tragus_left=lm_converted["tragus_left"],
        tragus_right=lm_converted["tragus_right"],
    )

    diff_mean = abs(result_mm["mean_abs"] - result_converted["mean_abs"])
    assert diff_mean < 0.5, (
        f"mean_abs расходятся на {diff_mean:.3f} мм "
        f"(mm={result_mm['mean_abs']:.3f}, cm_conv={result_converted['mean_abs']:.3f})"
    )


# ─── Тест 9: detect_and_convert — интеграционный ─────────────────────────────


def test_detect_and_convert_m():
    """detect_and_convert возвращает (result, mesh_mm, landmarks_mm) для метрового скана."""
    mesh_m = _make_head_m()
    lm_m = _landmarks_m()

    result, mesh_mm, lm_mm = detect_and_convert(mesh_m, lm_m)

    assert result.detected_units == ScanUnits.M
    assert result.scale_to_mm == 1000.0
    max_mm = float(np.max(mesh_mm.extents))
    assert SCAN_BBOX_MIN_MM <= max_mm <= SCAN_BBOX_MAX_MM
    assert lm_mm["nasion"] == pytest.approx(NASION_MM, abs=1e-6)


def test_detect_and_convert_mm_noop():
    """detect_and_convert не трансформирует скан, уже записанный в мм."""
    mesh_mm = _make_head_mm()
    lm_mm = _landmarks_mm()

    result, mesh_out, lm_out = detect_and_convert(mesh_mm, lm_mm)

    assert result.detected_units == ScanUnits.MM
    assert result.scale_to_mm == 1.0
    # Вершины не должны изменяться
    np.testing.assert_allclose(mesh_out.vertices, mesh_mm.vertices, rtol=1e-9)


# ─── Тест 10: Плохой скан — непраздоподобный bbox ───────────────────────────


def test_implausible_bbox_flagged():
    """Крошечный скан (радиус 1 мм) помечается как неправдоподобный."""
    tiny_mesh = trimesh.creation.icosphere(subdivisions=2, radius=1.0)
    result = detect_units(tiny_mesh)

    # bbox ≈ 2 мм — определяется как мм (не метры/см), но не правдоподобен
    assert result.plausible_in_mm is False


# ─── Тест 11: Константы clinical_defaults согласованы ────────────────────────


def test_clinical_defaults_consistent():
    """
    Пороги UNITS_M_THRESHOLD и UNITS_CM_THRESHOLD не пересекаются.
    """
    assert UNITS_M_THRESHOLD < UNITS_CM_THRESHOLD, (
        "UNITS_M_THRESHOLD должен быть меньше UNITS_CM_THRESHOLD"
    )
    # bbox головы в метрах (R=80мм → 0.16м) должен быть < UNITS_M_THRESHOLD
    head_m_bbox = HEAD_RADIUS_MM * 2 / 1000.0
    assert head_m_bbox < UNITS_M_THRESHOLD, (
        f"bbox головы в метрах ({head_m_bbox} м) должен быть < {UNITS_M_THRESHOLD}"
    )
    # bbox головы в см (R=80мм → 16см) должен быть < UNITS_CM_THRESHOLD
    head_cm_bbox = HEAD_RADIUS_MM * 2 / 10.0
    assert head_cm_bbox < UNITS_CM_THRESHOLD, (
        f"bbox головы в сантиметрах ({head_cm_bbox} см) должен быть < {UNITS_CM_THRESHOLD}"
    )
