"""
backend/tests/test_upload_gating.py

BL-05 (docs/audit/BUSINESS_LOGIC_AUDIT.md): проект создаётся только для
провалидированного скана. Пока проверка идёт — 409, скан не прошёл — 422.
"""

from uuid import uuid4

import pytest

from app.core.exceptions import AppError
from app.schemas.project import ProjectCreate
from app.services.project import create_project_service
from tests.fake_supabase import FakeDb

PATIENT = str(uuid4())
SCAN = str(uuid4())


def _db(validation_status: str) -> FakeDb:
    return FakeDb(
        {
            "patients": [{"id": PATIENT}],
            "scans": [
                {
                    "id": SCAN,
                    "patient_id": PATIENT,
                    "file_url": f"clinics/{uuid4()}/patients/{PATIENT}/s.stl",
                    "validation_status": validation_status,
                }
            ],
            "projects": [],
            "project_versions": [],
        }
    )


@pytest.mark.parametrize("status,code", [("pending", 409), ("invalid", 422)])
def test_project_not_created_for_unvalidated_scan(status, code):
    db = _db(status)
    with pytest.raises(AppError) as exc:
        create_project_service(ProjectCreate(patient_id=PATIENT, scan_id=SCAN), db=db)
    assert exc.value.status_code == code
    assert db.tables["projects"].rows == []


def test_project_created_for_valid_scan():
    db = _db("valid")
    create_project_service(ProjectCreate(patient_id=PATIENT, scan_id=SCAN), db=db)
    assert len(db.tables["projects"].rows) == 1
