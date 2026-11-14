"""
backend/tests/test_seed_script.py

scripts/seed_test_scan.py должен создавать данные, видимые под RLS:
клиника, привязанный к ней пользователь, пациент с clinic_id и файл скана
в папке клиники (тот же формат ключа, что принимает POST /scans).
HTTP-вызовы к Supabase подменены.
"""

import importlib.util
from pathlib import Path
from uuid import UUID

import pytest

from app.schemas.scan import ScanCreate

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_test_scan.py"


@pytest.fixture
def seed_module():
    spec = importlib.util.spec_from_file_location("seed_test_scan", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSupabase:
    def __init__(self, users, existing_patient=None):
        self.users = users
        self.existing_patient = existing_patient
        self.posts: list[tuple[str, dict, dict | None]] = []
        self.patches: list[tuple[str, dict]] = []
        self.uploads: list[str] = []

    def get(self, path, params=None):
        if path == "patients" and self.existing_patient:
            return [self.existing_patient]
        return []

    def post(self, path, data, params=None, prefer=None):
        self.posts.append((path, data, params))
        return [{"id": f"{path}-id", **data}]

    def patch(self, path, data, params=None):
        self.patches.append((path, data))
        return [data]

    def upload(self, path, file_bytes, content_type="model/stl"):
        self.uploads.append(path)
        return path


def _install(module, fake, monkeypatch):
    monkeypatch.setattr(module, "sb_get", fake.get)
    monkeypatch.setattr(module, "sb_post", fake.post)
    monkeypatch.setattr(module, "sb_patch", fake.patch)
    monkeypatch.setattr(module, "storage_upload", fake.upload)
    monkeypatch.setattr(module, "list_auth_users", lambda: fake.users)


def _posted(fake, table):
    return [data for path, data, _ in fake.posts if path == table]


def test_seed_creates_clinic_scoped_records(seed_module, monkeypatch):
    fake = FakeSupabase(users=[{"id": "u-1", "email": "dev@example.com"}])
    _install(seed_module, fake, monkeypatch)

    out = seed_module.seed("dev@example.com")
    clinic = seed_module.CLINIC_ID

    assert _posted(fake, "clinics")[0]["id"] == clinic
    profile = _posted(fake, "user_profiles")[0]
    assert profile == {"user_id": "u-1", "clinic_id": clinic, "role": "technician"}
    assert _posted(fake, "patients")[0]["clinic_id"] == clinic

    key = fake.uploads[0]
    assert key.startswith(f"clinics/{clinic}/patients/")
    ScanCreate(patient_id=UUID(int=1), file_url=key, file_format="stl")
    assert _posted(fake, "scans")[0]["file_url"] == key

    version = _posted(fake, "project_versions")[0]
    assert version["mesh_url"] == key and version["parent_version_id"] is None
    assert out["user_id"] == "u-1" and out["version_id"] == "project_versions-id"


def test_seed_assigns_clinic_to_existing_patient_without_one(seed_module, monkeypatch):
    fake = FakeSupabase(
        users=[{"id": "u-1", "email": "dev@example.com"}],
        existing_patient={"id": "p-old", "clinic_id": None},
    )
    _install(seed_module, fake, monkeypatch)

    seed_module.seed("dev@example.com")

    assert fake.patches == [("patients", {"clinic_id": seed_module.CLINIC_ID})]
    assert _posted(fake, "patients") == []


def test_seed_without_identifiable_user_skips_profile(seed_module, monkeypatch):
    fake = FakeSupabase(
        users=[{"id": "a", "email": "a@x"}, {"id": "b", "email": "b@x"}]
    )
    _install(seed_module, fake, monkeypatch)

    out = seed_module.seed(None)

    assert out["user_id"] is None
    assert _posted(fake, "user_profiles") == []


def test_seed_project_has_no_afo_type(seed_module, monkeypatch):
    """Q12: колонки projects.afo_type больше нет."""
    fake = FakeSupabase(users=[{"id": "u-1", "email": "dev@example.com"}])
    _install(seed_module, fake, monkeypatch)
    seed_module.seed("dev@example.com")
    project = _posted(fake, "projects")[0]
    assert "afo_type" not in project
    assert project["product_type"] == "cranial_helmet"
