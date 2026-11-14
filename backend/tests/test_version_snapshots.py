"""
backend/tests/test_version_snapshots.py

DB-13 (docs/audit/DATABASE_AND_SECURITY_AUDIT.md), решение Q7: каждая версия
содержит снимок ориентиров, зон и линий обрезки. Новая версия наследует
снимок родителя; при переводе единиц координаты масштабируются.
"""

from unittest.mock import patch
from uuid import uuid4

import pytest
import trimesh
from fastapi.testclient import TestClient

from app.main import app
from tests.db_override import TEST_USER, use_db
from tests.fake_supabase import FakeDb
from tests.test_head_metrics import _make_symmetric_head

SCAN = str(uuid4())
PROJECT = str(uuid4())
ROOT = str(uuid4())
CREATED = "2026-11-07T09:00:00+00:00"

GOOD_LANDMARKS = {
    "nasion": [0.0, 75.0, 0.0],
    "tragus_left": [-60.0, 0.0, 0.0],
    "tragus_right": [60.0, 0.0, 0.0],
}
# Совпадающие козелки — построить систему координат невозможно.
BROKEN_LANDMARKS = {
    "nasion": [0.0, 0.0, 0.0],
    "tragus_left": [0.0, 0.0, 0.0],
    "tragus_right": [0.0, 0.0, 0.0],
}


def _db(landmarks=None, legacy=None, zones=None, trim_lines=None) -> FakeDb:
    rows = []
    if legacy:
        rows.append(
            {
                "id": str(uuid4()),
                "scan_id": SCAN,
                "version_id": None,
                "source": "manual",
                "created_at": CREATED,
                **legacy,
            }
        )
    if landmarks:
        rows.append(
            {
                "id": str(uuid4()),
                "scan_id": SCAN,
                "version_id": ROOT,
                "source": "manual",
                "created_at": CREATED,
                **landmarks,
            }
        )
    return FakeDb(
        {
            "projects": [
                {
                    "id": PROJECT,
                    "scan_id": SCAN,
                    "workflow_state": {},
                    "current_step": 2,
                }
            ],
            "project_versions": [
                {
                    "id": ROOT,
                    "project_id": PROJECT,
                    "parent_version_id": None,
                    "mesh_url": f"clinics/{uuid4()}/s.stl",
                    "created_at": "2026-11-07T09:00:00+00:00",
                }
            ],
            "head_landmarks": rows,
            "clinics": [{"id": str(TEST_USER.clinic_id), "settings": {}}],
            "head_zones": zones or [],
            "trim_lines": trim_lines or [],
        }
    )


# ─── API ориентиров версии ────────────────────────────────────────────────────


def test_put_version_landmarks_stores_version_and_scan():
    db = _db()
    with use_db(db):
        resp = TestClient(app).put(
            f"/versions/{ROOT}/landmarks", json={**GOOD_LANDMARKS, "source": "manual"}
        )
    assert resp.status_code == 200, resp.text
    stored = db.tables["head_landmarks"].rows[0]
    assert stored["version_id"] == ROOT and stored["scan_id"] == SCAN
    assert resp.json()["version_id"] == ROOT


def test_get_version_landmarks_and_404():
    db = _db(landmarks=GOOD_LANDMARKS)
    with use_db(db):
        ok = TestClient(app).get(f"/versions/{ROOT}/landmarks")
        missing = TestClient(app).get(f"/versions/{uuid4()}/landmarks")
    assert ok.status_code == 200 and ok.json()["nasion"] == GOOD_LANDMARKS["nasion"]
    assert missing.status_code == 404


def test_head_metrics_uses_landmarks_of_the_version():
    mesh, nasion, tl, tr = _make_symmetric_head(width=120.0, length=150.0)
    db = _db(
        landmarks={"nasion": nasion, "tragus_left": tl, "tragus_right": tr},
        legacy=BROKEN_LANDMARKS,
    )
    with use_db(db), patch("app.api.geometry.load_version_mesh", return_value=mesh):
        resp = TestClient(app).post(
            "/geometry/head-metrics",
            json={"scan_id": SCAN, "version_id": ROOT, "h_slice": 30.0},
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["cephalic_index"] == pytest.approx(80.0, abs=2.0)


# ─── наследование снимка новой версией ────────────────────────────────────────


def _save(db, scale=1.0, **kw):
    from app.services.versioning import save_mesh_as_new_version

    service = FakeDb({t: db.tables[t].rows for t in db.tables})
    with patch("app.services.versioning.get_supabase", return_value=service):
        save_mesh_as_new_version(
            trimesh.creation.icosphere(subdivisions=1),
            parent_version_id=ROOT,
            db=db,
            coordinate_scale=scale,
            **kw,
        )
    new = [v for v in service.tables["project_versions"].rows if v["id"] != ROOT]
    return service, new


def _trim_line():
    return {
        "id": "tl-1",
        "version_id": ROOT,
        "line_type": "ear_cutout",
        "geometry_data": {
            "anchor_points": [[1.0, 2.0, 3.0]],
            "curve_points": [[1.0, 2.0, 3.0], [2.0, 2.0, 3.0]],
        },
    }


def test_new_version_inherits_landmarks_zones_and_trim_lines():
    zone = {
        "id": "z1",
        "project_id": PROJECT,
        "version_id": ROOT,
        "name": "forehead",
        "type": "angular_sector",
        "definition": {"angle_min_deg": -45},
        "color": "#fff",
    }
    db = _db(landmarks=GOOD_LANDMARKS, zones=[zone], trim_lines=[_trim_line()])
    service, new = _save(db)

    assert len(new) == 1
    vid = new[0]["id"]
    lms = [
        r for r in service.tables["head_landmarks"].rows if r.get("version_id") == vid
    ]
    assert (
        lms
        and lms[0]["nasion"] == GOOD_LANDMARKS["nasion"]
        and lms[0]["scan_id"] == SCAN
    )
    assert [
        z["name"]
        for z in service.tables["head_zones"].rows
        if z.get("version_id") == vid
    ] == ["forehead"]
    lines = [t for t in service.tables["trim_lines"].rows if t.get("version_id") == vid]
    assert lines and lines[0]["geometry_data"] == _trim_line()["geometry_data"]


def test_unit_conversion_scales_snapshot_and_drops_zones():
    zone = {
        "id": "z1",
        "project_id": PROJECT,
        "version_id": ROOT,
        "name": "forehead",
        "type": "angular_sector",
        "definition": {},
        "color": "#fff",
    }
    db = _db(landmarks=GOOD_LANDMARKS, zones=[zone], trim_lines=[_trim_line()])
    service, new = _save(db, scale=10.0)
    vid = new[0]["id"]

    lm = next(
        r for r in service.tables["head_landmarks"].rows if r.get("version_id") == vid
    )
    assert lm["tragus_right"] == [600.0, 0.0, 0.0]
    line = next(
        t for t in service.tables["trim_lines"].rows if t.get("version_id") == vid
    )
    assert line["geometry_data"]["curve_points"][1] == [20.0, 20.0, 30.0]
    assert not [
        z for z in service.tables["head_zones"].rows if z.get("version_id") == vid
    ]


def test_snapshot_failure_removes_new_version_and_file():
    from app.services.versioning import save_mesh_as_new_version

    db = _db(landmarks=GOOD_LANDMARKS)
    service = FakeDb({t: db.tables[t].rows for t in db.tables})
    service.table("head_landmarks").fail_insert = True

    with patch("app.services.versioning.get_supabase", return_value=service):
        with pytest.raises(RuntimeError):
            save_mesh_as_new_version(
                trimesh.creation.icosphere(subdivisions=1),
                parent_version_id=ROOT,
                db=db,
            )

    assert [v["id"] for v in service.tables["project_versions"].rows] == [ROOT]
    service.storage.from_.return_value.remove.assert_called_once()


# ─── workflow и зоны читают ориентиры рабочей версии ──────────────────────────


def test_analysis_step_requires_landmarks_of_working_version():
    from app.services.workflow import StepBlockedError, check_step_transition

    with pytest.raises(StepBlockedError):
        check_step_transition(PROJECT, 3, db=_db(legacy=GOOD_LANDMARKS))
    assert check_step_transition(PROJECT, 3, db=_db(landmarks=GOOD_LANDMARKS))[
        "allowed"
    ]


def test_default_zones_bound_to_working_version():
    from app.services.zones import save_default_zones_for_project

    db = _db(landmarks=GOOD_LANDMARKS)
    zones = save_default_zones_for_project(PROJECT, db=db)

    assert len(zones) == 6
    stored = db.tables["head_zones"].rows
    assert {z["version_id"] for z in stored} == {ROOT}
    # Система координат зон построена по ориентирам версии, а не единичная.
    assert stored[0]["definition"]["frame"]["origin"] == [0.0, 0.0, 0.0]
    assert stored[0]["definition"]["frame"]["R"][1] == pytest.approx([0.0, 1.0, 0.0])


def test_route_list_has_no_scan_level_landmark_write():
    paths = TestClient(app).get("/openapi.json").json()["paths"]
    assert "put" not in paths.get("/scans/{scan_id}/landmarks", {})
    assert {"get", "put"} <= set(paths["/versions/{version_id}/landmarks"])


def test_mesh_scale_helper_round_trip():
    from app.services.versioning import scale_points

    assert scale_points([[1, 2, 3], [4, 5, 6]], 2.0) == [
        [2.0, 4.0, 6.0],
        [8.0, 10.0, 12.0],
    ]
    assert scale_points(None, 2.0) is None
