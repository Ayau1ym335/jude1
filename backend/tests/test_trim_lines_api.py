"""
backend/tests/test_trim_lines_api.py

Q12 (DB-08): линии обрезки — только типы краниального шлема
(forehead / ear_cutout / lower_edge); legacy-типы AFO отклоняются.
"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.db_override import use_db
from tests.fake_supabase import FakeDb

CURVE = {"anchor_points": [[0, 0, 0], [1, 0, 0]], "curve_points": [[0, 0, 0]]}


def _db(version: str) -> FakeDb:
    return FakeDb({"project_versions": [{"id": version}], "trim_lines": []})


@pytest.mark.parametrize("line_type", ["forehead", "ear_cutout", "lower_edge"])
def test_helmet_line_types_saved(line_type):
    version = str(uuid4())
    db = _db(version)
    with use_db(db):
        resp = TestClient(app).post(
            "/trim-lines", json={"version_id": version, "line_type": line_type, **CURVE}
        )
    assert resp.status_code == 201, resp.text
    assert db.tables["trim_lines"].rows[0]["line_type"] == line_type


@pytest.mark.parametrize("line_type", ["proximal", "ankle", "distal"])
def test_legacy_afo_line_types_rejected(line_type):
    version = str(uuid4())
    db = _db(version)
    with use_db(db):
        resp = TestClient(app).post(
            "/trim-lines", json={"version_id": version, "line_type": line_type, **CURVE}
        )
    assert resp.status_code == 422
    assert db.tables["trim_lines"].rows == []
