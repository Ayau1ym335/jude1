"""
backend/tests/test_projects.py

Тесты для роутера и схем projects.

Решение Q12 (DB-08, BL-07): наследие AFO удалено. У проекта один тип —
product_type='cranial_helmet'; колонки afo_type и алиаса helmet_type нет,
устаревшие ключи в запросе игнорируются и в БД не уходят.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.api.projects import create_project
from app.core.auth import CurrentUser
from app.schemas.project import ProjectCreate, ProjectRead

LEGACY_FIELDS = ("afo_type", "helmet_type")


def test_project_schemas_have_no_afo_fields():
    for model in (ProjectCreate, ProjectRead):
        for field in LEGACY_FIELDS:
            assert field not in model.model_fields, f"{model.__name__}.{field}"
    assert not hasattr(ProjectCreate, "resolved_afo_type")


def test_project_create_ignores_legacy_keys():
    p = ProjectCreate.model_validate(
        {
            "patient_id": str(uuid4()),
            "scan_id": str(uuid4()),
            "afo_type": "posterior_leaf_spring",
            "helmet_type": "cranial_remolding",
        }
    )
    assert p.product_type == "cranial_helmet"
    assert not any(f in p.model_dump() for f in LEGACY_FIELDS)


def test_project_read_from_legacy_db_record():
    """Строка из ещё не мигрированной БД с afo_type читается без этого поля."""
    record = {
        "id": uuid4(),
        "patient_id": uuid4(),
        "scan_id": uuid4(),
        "afo_type": "posterior_leaf_spring",
        "created_at": datetime.now(timezone.utc),
        "status": "in_progress",
    }
    read = ProjectRead(**record)
    assert read.product_type == "cranial_helmet"
    assert not any(f in read.model_dump() for f in LEGACY_FIELDS)


def test_create_project_inserts_no_afo_type():
    pid = uuid4()
    sid = uuid4()
    payload = ProjectCreate(patient_id=pid, scan_id=sid)

    mock_db = MagicMock()
    scan_query = MagicMock()
    scan_query.select.return_value.eq.return_value.maybe_single.return_value.execute.return_value.data = {
        "id": str(sid),
        "patient_id": str(pid),
        "file_url": "clinics/c/patients/p/scan.stl",
        "validation_status": "valid",
    }

    insert_result = MagicMock()
    insert_result.data = [
        {
            "id": str(uuid4()),
            "patient_id": str(pid),
            "scan_id": str(sid),
            "product_type": "cranial_helmet",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "in_progress",
        }
    ]
    projects_table = MagicMock()
    projects_table.insert.return_value.execute.return_value = insert_result

    def table_router(table_name):
        if table_name == "scans":
            return scan_query
        elif table_name == "projects":
            return projects_table
        return MagicMock()

    mock_db.table.side_effect = table_router

    with patch("app.services.project.get_supabase", return_value=mock_db):
        res = create_project(payload, user=CurrentUser(id=uuid4()), db=mock_db)
        assert res.product_type == "cranial_helmet"

        call_args = projects_table.insert.call_args[0][0]
        assert call_args["product_type"] == "cranial_helmet"
        for field in LEGACY_FIELDS:
            assert field not in call_args, f"колонки {field} больше нет"


def test_project_current_step_default():
    """По умолчанию проект создаётся на шаге 1 (Скан)."""
    pid = uuid4()
    sid = uuid4()
    p = ProjectCreate(patient_id=pid, scan_id=sid)
    assert p.current_step == 1

    record = {
        "id": uuid4(),
        "patient_id": pid,
        "scan_id": sid,
        "created_at": datetime.now(timezone.utc),
    }
    read = ProjectRead(**record)
    assert read.current_step == 1


def test_update_project_changes_status_only():
    """
    PATCH /projects/{id} меняет только статус; шаг мастера и его состояние
    клиент выставить не может (BL-01) — такие поля отклоняются схемой.
    """
    import pytest
    from pydantic import ValidationError

    from app.api.projects import update_project
    from app.schemas.project import ProjectUpdate

    proj_id = uuid4()
    updated_row = {
        "id": str(proj_id),
        "patient_id": str(uuid4()),
        "scan_id": str(uuid4()),
        "current_step": 3,
        "workflow_state": {},
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "exported",
    }
    mock_db = MagicMock()
    table_mock = MagicMock()
    table_mock.update.return_value.eq.return_value.execute.return_value.data = [
        updated_row
    ]
    mock_db.table.return_value = table_mock

    res = update_project(
        project_id=proj_id, payload=ProjectUpdate(status="exported"), db=mock_db
    )
    assert res.status == "exported"
    assert table_mock.update.call_args[0][0] == {"status": "exported"}

    for forbidden in ({"current_step": 3}, {"workflow_state": {"shell_done": True}}):
        with pytest.raises(ValidationError):
            ProjectUpdate(**forbidden)
