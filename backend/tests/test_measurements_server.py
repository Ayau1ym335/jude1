"""
backend/tests/test_measurements_server.py

CLIN-02 / CLIN-03 (docs/audit/CLINICAL_LOGIC_AUDIT.md), решение Q3:
- измерения считает сервер по mesh и ориентирам версии; числа от клиента
  не принимаются;
- знаменатель CVAI — параметр (по умолчанию большая диагональ, протокол CHOA;
  опция — меньшая), он и все параметры сохраняются вместе с algorithm_version;
- запись хранит происхождение: версию, снимок ориентиров, хэш mesh.
"""

import hashlib
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.head_metrics import ALGORITHM_VERSION, compute_head_metrics, cvai
from tests.db_override import TEST_USER, use_db
from tests.fake_supabase import FakeDb
from tests.test_head_metrics import _make_symmetric_head

PATIENT = str(uuid4())
SCAN = str(uuid4())
PROJECT = str(uuid4())
VERSION = str(uuid4())
CREATED = "2026-11-07T09:00:00+00:00"


# ─── формула CVAI ─────────────────────────────────────────────────────────────


def test_cvai_default_denominator_is_longer_diagonal():
    cva, value = cvai(140.0, 130.0)
    assert cva == pytest.approx(10.0)
    assert value == pytest.approx(100 * 10 / 140)


def test_cvai_shorter_diagonal_option():
    _, value = cvai(140.0, 130.0, denominator="min")
    assert value == pytest.approx(100 * 10 / 130)


def test_cvai_rejects_unknown_denominator():
    with pytest.raises(ValueError):
        cvai(140.0, 130.0, denominator="mean")


def test_compute_head_metrics_reports_denominator_and_version():
    mesh, nasion, tl, tr = _make_symmetric_head()
    result = compute_head_metrics(
        mesh, nasion, tl, tr, h_slice=30.0, cvai_denominator="min"
    )
    assert result["cvai_denominator"] == "min"
    assert result["algorithm_version"] == ALGORITHM_VERSION


# ─── POST /versions/{id}/measurements ─────────────────────────────────────────


@pytest.fixture
def head():
    return _make_symmetric_head(width=120.0, length=150.0)


def _db(landmarks) -> FakeDb:
    rows = []
    if landmarks:
        nasion, tl, tr = landmarks
        rows.append(
            {
                "id": str(uuid4()),
                "scan_id": SCAN,
                "version_id": VERSION,
                "nasion": nasion,
                "tragus_left": tl,
                "tragus_right": tr,
            }
        )
    return FakeDb(
        {
            "project_versions": [
                {"id": VERSION, "project_id": PROJECT, "created_at": CREATED}
            ],
            "projects": [{"id": PROJECT, "scan_id": SCAN, "patient_id": PATIENT}],
            "scans": [{"id": SCAN, "patient_id": PATIENT}],
            "head_landmarks": rows,
            "head_measurements": [],
            # Клиника пользователя: протокол по умолчанию (не настраивался).
            "clinics": [{"id": str(TEST_USER.clinic_id), "settings": {}}],
        },
        defaults={"head_measurements": {"measured_at": CREATED}},
    )


def _post(db, mesh, body):
    with (
        use_db(db),
        patch("app.services.head_measurement.load_version_mesh", return_value=mesh),
    ):
        return TestClient(app).post(f"/versions/{VERSION}/measurements", json=body)


def test_server_computes_and_stores_measurement_with_provenance(head):
    mesh, nasion, tl, tr = head
    db = _db((nasion, tl, tr))

    resp = _post(db, mesh, {"h_slice": 30.0})

    assert resp.status_code == 201, resp.text
    row = db.tables["head_measurements"].rows[0]
    expected = compute_head_metrics(mesh, nasion, tl, tr, h_slice=30.0)
    for key in ("width_mm", "length_mm", "cephalic_index", "cvai_percent", "cva_mm"):
        assert row[key] == pytest.approx(expected[key]), key
    assert row["scan_id"] == SCAN and row["patient_id"] == PATIENT
    assert row["version_id"] == VERSION
    assert row["algorithm_version"] == ALGORITHM_VERSION
    params = row["params"]
    assert params["cvai_denominator"] == "max"
    assert params["h_slice"] == 30.0 and params["diag_angle_deg"] == 30.0
    assert params["landmarks"] == {
        "nasion": nasion,
        "tragus_left": tl,
        "tragus_right": tr,
    }
    assert (
        params["mesh_sha256"]
        == hashlib.sha256(mesh.export(file_type="stl")).hexdigest()
    )
    assert "trimesh" in params["library_versions"]


def test_denominator_option_is_applied_and_recorded(head):
    mesh, nasion, tl, tr = head
    db = _db((nasion, tl, tr))

    resp = _post(
        db, mesh, {"h_slice": 30.0, "cvai_denominator": "min", "diag_angle_deg": 40.0}
    )

    assert resp.status_code == 201, resp.text
    row = db.tables["head_measurements"].rows[0]
    assert row["params"]["cvai_denominator"] == "min"
    assert row["params"]["diag_angle_deg"] == 40.0


def test_client_supplied_numbers_are_rejected(head):
    mesh, nasion, tl, tr = head
    db = _db((nasion, tl, tr))

    resp = _post(
        db, mesh, {"h_slice": 30.0, "cvai_percent": 0.1, "algorithm_version": "v9"}
    )

    assert resp.status_code == 422
    assert db.tables["head_measurements"].rows == []


def test_measurement_requires_version_landmarks(head):
    mesh, *_ = head
    resp = _post(_db(None), mesh, {"h_slice": 30.0})
    assert resp.status_code == 422


def test_measurement_for_invisible_version_is_404(head):
    mesh, nasion, tl, tr = head
    db = _db((nasion, tl, tr))
    with (
        use_db(db),
        patch("app.services.head_measurement.load_version_mesh", return_value=mesh),
    ):
        resp = TestClient(app).post(f"/versions/{uuid4()}/measurements", json={})
    assert resp.status_code == 404


def test_client_numbers_endpoint_removed():
    paths = TestClient(app).get("/openapi.json").json()["paths"]
    assert "/scans/{scan_id}/measurements" not in paths
    assert "post" in paths["/versions/{version_id}/measurements"]
