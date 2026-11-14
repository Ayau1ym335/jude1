"""
backend/tests/test_clinic_protocol.py

DB-12 / DB-10 / CLIN-01 / CLIN-05 (docs/audit/), решения Q1, Q2, Q3, Q8:
- протокол клиники (clinics.settings): знаменатель CVAI, угол диагоналей,
  лимиты коррекции, пороги классификации; по умолчанию порогов нет —
  только числа «не клинический вывод»;
- менять протокол может только clinic_admin; у протокола есть версия;
- измерение без явных параметров берёт их из протокола и записывает версию.
"""

import re
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.core.auth import CurrentUser
from app.main import app
from tests.db_override import TEST_USER, use_db
from tests.fake_supabase import FakeDb
from tests.test_head_metrics import _make_symmetric_head

CLINIC = str(TEST_USER.clinic_id)
ADMIN = CurrentUser(
    id=UUID(int=7), role="clinic_admin", clinic_id=TEST_USER.clinic_id, access_token="t"
)
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"


def _db(settings=None) -> FakeDb:
    return FakeDb(
        {"clinics": [{"id": CLINIC, "name": "C", "settings": settings or {}}]}
    )


def test_default_protocol_has_no_thresholds():
    with use_db(_db()):
        resp = TestClient(app).get("/clinics/me/protocol")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["cvai_thresholds"] is None and body["ci_thresholds"] is None
    assert body["cvai_denominator"] == "max"
    assert body["diag_angle_deg"] == 30.0
    assert (body["correction_max_add_mm"], body["correction_max_remove_mm"]) == (
        10.0,
        5.0,
    )
    assert body["version"] == 0


def test_technician_cannot_change_protocol():
    db = _db()
    with use_db(db):
        resp = TestClient(app).put(
            "/clinics/me/protocol", json={"cvai_denominator": "min"}
        )
    assert resp.status_code == 403
    assert db.tables["clinics"].rows[0]["settings"] == {}


def test_clinic_admin_updates_protocol_and_version_increments():
    db = _db()
    body = {
        "cvai_denominator": "min",
        "diag_angle_deg": 40.0,
        "cvai_thresholds": {"mild": 3.5, "moderate": 7.0, "severe": 10.0},
        "approved_by": "Ведущий специалист клиники",
    }
    with use_db(db, user=ADMIN):
        first = TestClient(app).put("/clinics/me/protocol", json=body)
        second = TestClient(app).put("/clinics/me/protocol", json=body)

    assert first.status_code == 200, first.text
    assert first.json()["version"] == 1 and second.json()["version"] == 2
    stored = db.tables["clinics"].rows[0]["settings"]["protocol"]
    assert stored["cvai_denominator"] == "min"
    assert stored["updated_by"] == str(ADMIN.id)


def test_thresholds_must_ascend():
    with use_db(_db(), user=ADMIN):
        resp = TestClient(app).put(
            "/clinics/me/protocol",
            json={"cvai_thresholds": {"mild": 7.0, "moderate": 3.5, "severe": 10.0}},
        )
    assert resp.status_code == 422


def test_measurement_uses_protocol_and_records_its_version():
    mesh, nasion, tl, tr = _make_symmetric_head()
    project, version, scan, patient = (str(uuid4()) for _ in range(4))
    protocol = {"version": 3, "cvai_denominator": "min", "diag_angle_deg": 40.0}
    db = FakeDb(
        {
            "clinics": [{"id": CLINIC, "settings": {"protocol": protocol}}],
            "project_versions": [{"id": version, "project_id": project}],
            "projects": [{"id": project, "scan_id": scan}],
            "scans": [{"id": scan, "patient_id": patient}],
            "head_landmarks": [
                {
                    "version_id": version,
                    "nasion": nasion,
                    "tragus_left": tl,
                    "tragus_right": tr,
                }
            ],
            "head_measurements": [],
        },
        defaults={"head_measurements": {"measured_at": "2026-11-07T10:00:00+00:00"}},
    )
    with (
        use_db(db),
        patch("app.services.head_measurement.load_version_mesh", return_value=mesh),
    ):
        resp = TestClient(app).post(
            f"/versions/{version}/measurements", json={"h_slice": 30.0}
        )

    assert resp.status_code == 201, resp.text
    params = db.tables["head_measurements"].rows[0]["params"]
    assert params["cvai_denominator"] == "min"
    assert params["diag_angle_deg"] == 40.0
    assert params["protocol_version"] == 3


def test_migration_adds_settings_and_clinic_admin_role():
    sql = "\n".join(
        f.read_text(encoding="utf-8").lower() for f in MIGRATIONS.glob("*.sql")
    )
    assert "alter table clinics add column if not exists settings jsonb" in sql
    assert "update user_profiles set role = 'clinic_admin' where role = 'admin'" in sql
    assert re.search(r"check \(role in \('technician',\s*'clinic_admin'\)\)", sql)
    assert re.search(
        r"create policy \"clinics_update_clinic_admin\"\s+on clinics\s+for update", sql
    )


def test_no_inline_clinical_numbers_in_services():
    """CLIN-05: порог «симметрично» и границы масштаба — в clinical_defaults."""
    services = Path(__file__).resolve().parents[1] / "app" / "services"
    head_metrics = (services / "head_metrics.py").read_text(encoding="utf-8")
    validator = (services / "geometry" / "validator.py").read_text(encoding="utf-8")
    assert "threshold_diff_mm: float = 0.5" not in head_metrics
    assert "MIN_SCALE_MM: float = 50.0" not in validator


def test_preview_metrics_follow_protocol_denominator():
    """Показанные метрики и сохранённые считаются с одним знаменателем."""
    mesh, nasion, tl, tr = _make_symmetric_head()
    scan = str(uuid4())
    db = FakeDb(
        {
            "clinics": [
                {
                    "id": CLINIC,
                    "settings": {"protocol": {"version": 1, "cvai_denominator": "min"}},
                }
            ],
            "head_landmarks": [
                {
                    "scan_id": scan,
                    "version_id": None,
                    "nasion": nasion,
                    "tragus_left": tl,
                    "tragus_right": tr,
                }
            ],
        }
    )
    with use_db(db), patch("app.api.geometry.load_mesh_from_url", return_value=mesh):
        resp = TestClient(app).post(
            "/geometry/head-metrics", json={"scan_id": scan, "h_slice": 30.0}
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["cvai_denominator"] == "min"
