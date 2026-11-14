"""
backend/tests/test_validation_units.py

GEO-05 (docs/audit/GEOMETRY_ENGINE_AUDIT.md), решение Q6:
единицы скана определяются ДО проверки масштаба. Скан головы в метрах или
сантиметрах — валиден и требует подтверждения единиц в один клик;
масштаб проверяется по размеру после перевода в мм.
"""

from unittest.mock import MagicMock, patch

import pytest
import trimesh

from app.services.geometry.validator import validate_mesh
from app.services.units import detect_units

UNITS_WARNING = "UNITS_CONFIRMATION_REQUIRED"


def _head_file(tmp_path, radius: float) -> str:
    """Икосфера-«голова» с максимальным габаритом 2·radius в единицах файла."""
    path = tmp_path / f"head_{radius}.stl"
    trimesh.creation.icosphere(subdivisions=3, radius=radius).export(path)
    return str(path)


@pytest.mark.parametrize(
    "radius,units",
    [(0.08, "m"), (8.0, "cm")],
)
def test_head_in_m_or_cm_is_valid_and_needs_unit_confirmation(tmp_path, radius, units):
    result = validate_mesh(_head_file(tmp_path, radius))
    assert result["valid"], result["errors"]
    assert "INVALID_SCALE" not in result["errors"]
    assert result["units"]["detected_units"] == units
    assert UNITS_WARNING in result["warnings"]


def test_head_in_mm_is_valid_without_warning(tmp_path):
    result = validate_mesh(_head_file(tmp_path, 80.0))
    assert result["valid"]
    assert result["units"]["detected_units"] == "mm"
    assert result["warnings"] == []


def test_implausible_mm_size_is_valid_but_ambiguous(tmp_path):
    # 250 мм — больше правдоподобного габарита головы (220), но не абсурдно.
    result = validate_mesh(_head_file(tmp_path, 125.0))
    assert result["valid"]
    assert result["units"]["ambiguous"] is True
    assert UNITS_WARNING in result["warnings"]


@pytest.mark.parametrize("radius", [0.001, 4000.0])
def test_absurd_size_after_conversion_is_invalid_scale(tmp_path, radius):
    # 0.002 м → 2 мм; 8000 мм — вне инженерных границ 50–5000 мм.
    result = validate_mesh(_head_file(tmp_path, radius))
    assert not result["valid"]
    assert "INVALID_SCALE" in result["errors"]


def test_detect_units_reports_ambiguity():
    plausible = detect_units(trimesh.creation.icosphere(radius=0.08))
    implausible = detect_units(trimesh.creation.icosphere(radius=125.0))
    assert plausible.ambiguous is False
    assert implausible.ambiguous is True


def test_background_validation_marks_meter_scan_valid_with_warning(tmp_path):
    from app.services.scan_validation import validate_scan

    path = _head_file(tmp_path, 0.08)
    db = MagicMock()

    with (
        patch(
            "app.services.scan_validation.download_scan_file_to_tempfile",
            return_value=path,
        ),
        patch("app.services.scan_validation.create_preview_mesh", return_value=None),
        patch("app.services.scan_validation.os.remove"),
    ):
        assert validate_scan("scan-1", "clinics/x/head.stl", db=db) == "valid"

    update = db.table.return_value.update.call_args[0][0]
    assert update["validation_status"] == "valid"
    assert [e["type"] for e in update["validation_errors"]] == [UNITS_WARNING]
