"""
backend/tests/test_preview_storage.py

Превью скана лежит в папке клиники исходного файла: политики бакета scan-files
открывают только clinics/<clinic_id>/… (SEC-03). Проверка на настоящих
политиках — tests/integration/test_rls.py.
"""

import re
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
import trimesh

from app.schemas.scan import STORAGE_KEY_PATTERN
from app.services.scan_validation import preview_storage_key, validate_scan

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
CLINIC = str(uuid4())
PATIENT = str(uuid4())
SCAN = str(uuid4())
SOURCE = f"clinics/{CLINIC}/patients/{PATIENT}/head.stl"


def test_preview_key_is_in_clinic_folder_and_valid():
    key = preview_storage_key(SOURCE, SCAN)
    assert key == f"clinics/{CLINIC}/patients/{PATIENT}/previews/preview_{SCAN}.stl"
    assert STORAGE_KEY_PATTERN.match(key)


@pytest.mark.parametrize("ext", ["stl", "obj", "ply", "STL"])
def test_preview_key_keeps_source_format(ext):
    key = preview_storage_key(f"clinics/{CLINIC}/head.{ext}", SCAN)
    assert key.endswith(f"preview_{SCAN}.{ext}")
    assert STORAGE_KEY_PATTERN.match(key)


@pytest.mark.parametrize(
    "source",
    [
        f"{PATIENT}/head.stl",  # старый ключ без папки клиники (до P0)
        "previews/preview_x.stl",
        f"clinics/not-a-uuid/{PATIENT}/head.stl",
        f"clinics/{CLINIC}/../{CLINIC}/head.stl",
    ],
)
def test_no_preview_key_outside_clinic_folder(source):
    assert preview_storage_key(source, SCAN) is None


def _validate(file_url: str, tmp_path, mesh) -> MagicMock:
    source = tmp_path / "source.stl"
    trimesh.creation.icosphere(radius=80.0).export(source)
    db = MagicMock()
    with (
        patch(
            "app.services.scan_validation.download_scan_file_to_tempfile",
            return_value=str(source),
        ),
        patch("app.services.scan_validation.create_preview_mesh", return_value=mesh),
    ):
        assert validate_scan(SCAN, file_url, db=db) == "valid"
    return db


def test_validation_uploads_preview_to_clinic_folder(tmp_path):
    db = _validate(SOURCE, tmp_path, trimesh.creation.icosphere(radius=80.0))
    upload = db.storage.from_.return_value.upload
    path = upload.call_args.kwargs["path"]
    assert path.startswith(f"clinics/{CLINIC}/")
    update = db.table.return_value.update.call_args[0][0]
    assert update["preview_mesh_url"] == path


def test_legacy_key_gets_no_preview_but_scan_stays_valid(tmp_path):
    db = _validate(
        f"{PATIENT}/head.stl", tmp_path, trimesh.creation.icosphere(radius=80.0)
    )
    db.storage.from_.return_value.upload.assert_not_called()
    update = db.table.return_value.update.call_args[0][0]
    assert "preview_mesh_url" not in update


def test_migration_clears_previews_outside_clinic_folders():
    sql = "\n".join(
        f.read_text(encoding="utf-8").lower() for f in MIGRATIONS.glob("*.sql")
    )
    assert re.search(
        r"update scans\s+set preview_mesh_url = null,\s*preview_face_count = null"
        r"\s+where preview_mesh_url not like 'clinics/%'",
        sql,
    )
