"""
backend/tests/test_versions.py

GEO-04 / BL-04 (docs/audit/GEOMETRY_ENGINE_AUDIT.md, BUSINESS_LOGIC_AUDIT.md),
решения Q6/Q7:
- у каждого проекта есть корневая версия (исходный скан, неизменна);
- геометрические операции работают с mesh версии, а не с исходным сканом,
  поэтому правки накапливаются по линейной истории;
- viewer получает mesh версии по подписанной ссылке после проверки доступа (RLS).
"""

import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
import trimesh
from fastapi.testclient import TestClient

from app.core.exceptions import AppError
from app.main import app
from app.schemas.project import ProjectCreate
from tests.db_override import use_db
from tests.fake_supabase import FakeDb

PATIENT = str(uuid4())
SCAN = str(uuid4())
PROJECT = str(uuid4())
ROOT = str(uuid4())
SCAN_KEY = f"clinics/{uuid4()}/patients/{PATIENT}/{uuid4()}.stl"
VERSION_KEY = f"processed/{PROJECT}/{uuid4()}.stl"


def _db(versions=None):
    return FakeDb(
        {
            "patients": [{"id": PATIENT}],
            "scans": [
                {
                    "id": SCAN,
                    "patient_id": PATIENT,
                    "file_url": SCAN_KEY,
                    "validation_status": "valid",
                }
            ],
            "projects": [],
            "project_versions": versions or [],
        }
    )


# ─── корневая версия ──────────────────────────────────────────────────────────


def test_create_project_creates_root_version_from_scan():
    from app.services.project import create_project_service

    db = _db()
    author = uuid4()
    project = create_project_service(
        ProjectCreate(patient_id=PATIENT, scan_id=SCAN), db=db, author_id=author
    )

    versions = db.tables["project_versions"].inserted
    assert len(versions) == 1
    root = versions[0]
    assert root["project_id"] == str(project.id)
    assert root["parent_version_id"] is None
    assert root["mesh_url"] == SCAN_KEY
    assert root["author_id"] == str(author)


def test_create_project_is_rolled_back_if_root_version_fails():
    from app.services.project import create_project_service

    db = _db()
    db.table("project_versions").fail_insert = True
    service_db = FakeDb({"projects": []})

    with patch("app.services.project.get_supabase", return_value=service_db):
        with pytest.raises(AppError) as exc:
            create_project_service(
                ProjectCreate(patient_id=PATIENT, scan_id=SCAN), db=db
            )

    assert exc.value.status_code == 502
    assert service_db.tables["projects"].deleted, "проект без версии должен быть удалён"


def test_initial_version_endpoint_is_idempotent():
    from app.services.project import create_initial_project_version_service

    db = _db(
        versions=[
            {
                "id": ROOT,
                "project_id": PROJECT,
                "parent_version_id": None,
                "mesh_url": SCAN_KEY,
                "created_at": "2026-11-07T09:00:00+00:00",
            }
        ]
    )
    db.tables["projects"].rows.append({"id": PROJECT, "scan_id": SCAN})

    version = create_initial_project_version_service(PROJECT, db=db)

    assert str(version.id) == ROOT
    assert db.tables["project_versions"].inserted == []


def test_working_version_is_latest():
    from app.services.versioning import get_working_version

    db = _db(
        versions=[
            {
                "id": ROOT,
                "project_id": PROJECT,
                "created_at": "2026-11-07T09:00:00+00:00",
            },
            {
                "id": "v2",
                "project_id": PROJECT,
                "created_at": "2026-11-07T11:00:00+00:00",
            },
            {
                "id": "v1",
                "project_id": PROJECT,
                "created_at": "2026-11-07T10:00:00+00:00",
            },
        ]
    )
    assert get_working_version(PROJECT, db=db)["id"] == "v2"


# ─── геометрия на mesh версии ─────────────────────────────────────────────────


@pytest.fixture
def mesh_files(tmp_path):
    """Разные mesh для скана и для версии — чтобы видеть, какой загружен."""
    scan_mesh = trimesh.creation.icosphere(subdivisions=2, radius=70.0)
    version_mesh = trimesh.creation.icosphere(subdivisions=3, radius=90.0)
    files = {SCAN_KEY: tmp_path / "scan.stl", VERSION_KEY: tmp_path / "version.stl"}
    scan_mesh.export(files[SCAN_KEY])
    version_mesh.export(files[VERSION_KEY])

    def download(url, db=None):
        tmp = Path(tempfile.mkdtemp()) / Path(url).name
        shutil.copy(files[url], tmp)
        return str(tmp)

    with (
        patch("app.services.mesh_loader.download_scan_file_to_tempfile", download),
        patch("app.services.mesh_loader.get_supabase", return_value=MagicMock()),
    ):
        yield {
            "scan_faces": len(scan_mesh.faces),
            "version_faces": len(version_mesh.faces),
        }


def _version_db():
    return _db(
        versions=[
            {
                "id": ROOT,
                "project_id": PROJECT,
                "parent_version_id": None,
                "mesh_url": VERSION_KEY,
                "created_at": "2026-11-07T09:00:00+00:00",
            },
        ]
    )


def test_load_version_mesh_reads_version_file(mesh_files):
    from app.services.mesh_loader import load_version_mesh

    mesh = load_version_mesh(ROOT, db=_version_db())
    assert len(mesh.faces) == mesh_files["version_faces"]


def test_load_version_mesh_hidden_by_rls_is_not_found(mesh_files):
    from app.services.mesh_loader import load_version_mesh

    with pytest.raises(ValueError):
        load_version_mesh(str(uuid4()), db=_version_db())


def test_smoothing_starts_from_parent_version_mesh(mesh_files):
    captured = {}

    def fake_save(mesh, parent_version_id, author_type="human", db=None, **_):
        captured["faces"] = len(mesh.faces)
        captured["parent"] = parent_version_id
        return "processed/new.stl"

    with (
        use_db(_version_db()),
        patch("app.api.geometry.save_mesh_as_new_version", fake_save),
    ):
        resp = TestClient(app).post(
            "/geometry/apply-smoothing",
            json={"scan_id": SCAN, "version_id": ROOT, "center_point": [0, 0, 70]},
        )

    assert resp.status_code == 200, resp.text
    assert captured == {"faces": mesh_files["version_faces"], "parent": ROOT}


def test_detect_units_on_version_mesh(mesh_files):
    with use_db(_version_db()):
        resp = TestClient(app).post(
            "/geometry/detect-units", json={"scan_id": SCAN, "version_id": ROOT}
        )
    assert resp.status_code == 200, resp.text
    # Скан — сфера R=70 (габарит 140), версия — R=90 (габарит 180).
    assert resp.json()["max_extent_raw"] == pytest.approx(180.0, abs=1.0)


# ─── подписанная ссылка на mesh версии ────────────────────────────────────────


def test_version_mesh_url_is_signed_after_rls_check():
    service = MagicMock()
    service.storage.from_.return_value.create_signed_url.return_value = {
        "signedURL": "https://storage/signed?token=x"
    }
    with (
        use_db(_version_db()),
        patch("app.services.versioning.get_supabase", return_value=service),
    ):
        ok = TestClient(app).get(f"/projects/{PROJECT}/versions/{ROOT}/mesh")
        hidden = TestClient(app).get(f"/projects/{PROJECT}/versions/{uuid4()}/mesh")

    assert ok.status_code == 200, ok.text
    assert ok.json()["url"] == "https://storage/signed?token=x"
    assert ok.json()["file_format"] == "stl"
    service.storage.from_.return_value.create_signed_url.assert_called_once()
    assert (
        service.storage.from_.return_value.create_signed_url.call_args[0][0]
        == VERSION_KEY
    )
    assert hidden.status_code == 404
