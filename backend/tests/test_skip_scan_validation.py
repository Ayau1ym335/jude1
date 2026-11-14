"""
backend/tests/test_skip_scan_validation.py

SKIP_SCAN_VALIDATION: временный обход геометрических проверок скана для
разработки. Работает только при ENVIRONMENT=development.
"""

from unittest.mock import MagicMock, patch

import trimesh

from app.core.config import Settings
from app.services.scan_validation import validate_scan

FILE = "clinics/c/patients/p/head.stl"


def test_skip_flag_off_by_default():
    assert Settings.from_env({}).skip_scan_validation is False


def test_skip_flag_works_in_development():
    s = Settings.from_env({"SKIP_SCAN_VALIDATION": "true"})
    assert s.skip_scan_validation is True


def test_skip_flag_ignored_outside_development():
    for env in ("staging", "production"):
        s = Settings.from_env({"SKIP_SCAN_VALIDATION": "true", "ENVIRONMENT": env})
        assert s.skip_scan_validation is False


def _run(tmp_path, result, skip):
    source = tmp_path / "head.stl"
    trimesh.creation.icosphere(radius=80.0).export(source)
    db = MagicMock()
    settings = MagicMock(skip_scan_validation=skip)
    with (
        patch(
            "app.services.scan_validation.download_scan_file_to_tempfile",
            return_value=str(source),
        ),
        patch("app.services.scan_validation.validate_mesh", return_value=result),
        patch("app.services.scan_validation.create_preview_mesh", return_value=None),
        patch("app.services.scan_validation.get_settings", return_value=settings),
    ):
        status = validate_scan("scan-1", FILE, db=db)
    return status, db.table.return_value.update.call_args[0][0]


GEOMETRY_ERRORS = {"valid": False, "errors": ["NOT_WATERTIGHT", "INVALID_SCALE"]}


def test_geometry_errors_block_scan_normally(tmp_path):
    status, _ = _run(tmp_path, GEOMETRY_ERRORS, skip=False)
    assert status == "invalid"


def test_geometry_errors_do_not_block_scan_when_skipped(tmp_path):
    status, update = _run(tmp_path, GEOMETRY_ERRORS, skip=True)
    assert status == "valid"
    # Замечания остаются видны как предупреждения
    assert {i["type"] for i in update["validation_errors"]} == {
        "NOT_WATERTIGHT",
        "INVALID_SCALE",
    }


def test_unreadable_file_still_invalid_when_skipped(tmp_path):
    status, _ = _run(
        tmp_path, {"valid": False, "errors": ["INVALID_FORMAT"]}, skip=True
    )
    assert status == "invalid"
