"""
backend/tests/test_workflow.py

Шаги мастера краниального шлема — состояние принадлежит серверу (BL-01/02,
docs/audit/BUSINESS_LOGIC_AUDIT.md).

Признаки готовности шагов выводятся из фактов, а не из флагов клиента:
  - метки: у рабочей версии есть три ориентира;
  - асимметрия: сервер рассчитал карту для текущего набора меток
    (смена меток или перевод единиц делает факт недействительным);
  - коррекция: подтверждена для текущей рабочей версии (любая новая правка
    сбрасывает подтверждение), и только после расчёта асимметрии;
  - оболочка: операции пока нет — экспорт недоступен (решение Q9).

check-step сам сохраняет шаг; клиент не может выставить шаг или флаги.
"""

from unittest.mock import patch
from uuid import uuid4

import pytest
import trimesh
from fastapi.testclient import TestClient

from app.main import app
from app.services.workflow import (
    STEP_ANALYSIS,
    STEP_CORRECTION,
    STEP_EXPORT,
    STEP_LANDMARKS,
    STEP_SCAN,
    STEP_SHELL,
    StepBlockedError,
    check_step_transition,
    confirm_correction,
    get_workflow_facts,
    record_asymmetry,
)
from tests.db_override import use_db
from tests.fake_supabase import FakeDb

LANDMARKS = {
    "nasion": [0.0, 75.0, 0.0],
    "tragus_left": [-60.0, 0.0, 0.0],
    "tragus_right": [60.0, 0.0, 0.0],
}


class Project:
    """Проект с линейной историей версий в in-memory БД."""

    def __init__(self, current_step: int = 1, landmarks: dict | None = None):
        self.id = str(uuid4())
        self.scan_id = str(uuid4())
        self.db = FakeDb(
            {
                "projects": [
                    {
                        "id": self.id,
                        "scan_id": self.scan_id,
                        "current_step": current_step,
                        "workflow_state": {},
                    }
                ],
                "project_versions": [],
                "head_landmarks": [],
            }
        )
        self._clock = 0
        self.root = self.add_version(landmarks)

    def add_version(self, landmarks: dict | None = None) -> str:
        """Новая рабочая версия (как после коррекции или перевода единиц)."""
        self._clock += 1
        vid = str(uuid4())
        self.db.tables["project_versions"].rows.append(
            {
                "id": vid,
                "project_id": self.id,
                "created_at": f"2026-11-07T10:00:{self._clock:02d}+00:00",
            }
        )
        if landmarks:
            self.set_landmarks(vid, landmarks)
        return vid

    def set_landmarks(self, version_id: str, landmarks: dict) -> None:
        rows = self.db.tables["head_landmarks"].rows
        rows[:] = [r for r in rows if r["version_id"] != version_id]
        rows.append(
            {
                "id": str(uuid4()),
                "scan_id": self.scan_id,
                "version_id": version_id,
                **landmarks,
            }
        )

    @property
    def row(self) -> dict:
        return self.db.tables["projects"].rows[0]

    def check(self, step: int, confirmed: bool = False) -> dict:
        return check_step_transition(self.id, step, db=self.db, confirmed=confirmed)


# ─── шаги 1 и 2 всегда доступны ──────────────────────────────────────────────


@pytest.mark.parametrize("step", [STEP_SCAN, STEP_LANDMARKS])
def test_scan_and_landmarks_steps_always_allowed(step):
    assert Project().check(step)["allowed"] is True


def test_allowed_transition_is_persisted_by_server():
    p = Project(landmarks=LANDMARKS)
    result = p.check(STEP_ANALYSIS)
    assert result["current_step"] == STEP_ANALYSIS
    assert p.row["current_step"] == STEP_ANALYSIS


# ─── анализ: метки рабочей версии ─────────────────────────────────────────────


def test_analysis_blocked_without_landmarks():
    p = Project()
    with pytest.raises(StepBlockedError) as exc:
        p.check(STEP_ANALYSIS)
    assert exc.value.blocked_by_step == STEP_LANDMARKS
    assert p.row["current_step"] == 1


def test_analysis_allowed_with_landmarks():
    assert Project(landmarks=LANDMARKS).check(STEP_ANALYSIS)["allowed"] is True


# ─── коррекция: факт расчёта асимметрии ───────────────────────────────────────


def test_correction_blocked_without_asymmetry():
    p = Project(landmarks=LANDMARKS)
    with pytest.raises(StepBlockedError) as exc:
        p.check(STEP_CORRECTION)
    assert exc.value.blocked_by_step == STEP_ANALYSIS


def test_correction_allowed_after_server_recorded_asymmetry():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    assert p.check(STEP_CORRECTION)["allowed"] is True


def test_changing_landmarks_invalidates_asymmetry():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    p.set_landmarks(p.root, {**LANDMARKS, "nasion": [0.0, 80.0, 0.0]})

    assert get_workflow_facts(p.id, db=p.db)["asymmetry_calculated"] is False
    with pytest.raises(StepBlockedError):
        p.check(STEP_CORRECTION)


def test_unit_conversion_invalidates_asymmetry():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    scaled = {k: [c * 10 for c in v] for k, v in LANDMARKS.items()}
    p.add_version(scaled)

    assert get_workflow_facts(p.id, db=p.db)["asymmetry_calculated"] is False


def test_smoothing_keeps_asymmetry_valid():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    p.add_version(LANDMARKS)  # коррекция: ориентиры перенесены без изменений

    assert get_workflow_facts(p.id, db=p.db)["asymmetry_calculated"] is True


# ─── оболочка и экспорт ───────────────────────────────────────────────────────


def test_shell_blocked_until_correction_confirmed():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    with pytest.raises(StepBlockedError) as exc:
        p.check(STEP_SHELL)
    assert exc.value.blocked_by_step == STEP_CORRECTION

    confirm_correction(p.id, db=p.db)
    assert p.check(STEP_SHELL)["allowed"] is True


def test_correction_cannot_be_confirmed_before_asymmetry():
    p = Project(landmarks=LANDMARKS)
    with pytest.raises(StepBlockedError) as exc:
        confirm_correction(p.id, db=p.db)
    assert exc.value.blocked_by_step == STEP_ANALYSIS


def test_new_edit_after_confirmation_requires_reconfirmation():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    confirm_correction(p.id, db=p.db)
    p.add_version(LANDMARKS)

    assert get_workflow_facts(p.id, db=p.db)["correction_done"] is False


def test_export_blocked_without_shell_operation():
    p = Project(landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)
    confirm_correction(p.id, db=p.db)
    with pytest.raises(StepBlockedError) as exc:
        p.check(STEP_EXPORT)
    assert exc.value.blocked_by_step == STEP_SHELL


# ─── возврат к меткам после коррекции ─────────────────────────────────────────


def test_back_to_landmarks_after_correction_requires_confirmation():
    p = Project(current_step=STEP_CORRECTION, landmarks=LANDMARKS)
    record_asymmetry(p.root, db=p.db)

    result = p.check(STEP_LANDMARKS)
    assert result["requires_confirmation"] is True
    assert p.row["current_step"] == STEP_CORRECTION, "без подтверждения шаг не меняется"

    confirmed = p.check(STEP_LANDMARKS, confirmed=True)
    assert confirmed["requires_confirmation"] is False
    assert p.row["current_step"] == STEP_LANDMARKS


def test_back_to_landmarks_from_step2_no_confirmation():
    p = Project(current_step=STEP_LANDMARKS)
    assert p.check(STEP_LANDMARKS)["requires_confirmation"] is False


# ─── ошибки ───────────────────────────────────────────────────────────────────


def test_invalid_step_raises_error():
    with pytest.raises(StepBlockedError):
        Project().check(7)


def test_project_not_found_raises_error():
    with pytest.raises(StepBlockedError):
        check_step_transition(str(uuid4()), STEP_SCAN, db=Project().db)


# ─── API ──────────────────────────────────────────────────────────────────────


def test_patch_project_rejects_step_and_workflow_state():
    p = Project()
    with use_db(p.db):
        client = TestClient(app)
        step = client.patch(f"/projects/{p.id}", json={"current_step": 6})
        state = client.patch(
            f"/projects/{p.id}", json={"workflow_state": {"shell_done": True}}
        )
    assert step.status_code == 422
    assert state.status_code == 422
    assert p.row["current_step"] == 1 and p.row["workflow_state"] == {}


def test_client_flag_endpoints_removed():
    paths = TestClient(app).get("/openapi.json").json()["paths"]
    assert "/projects/{project_id}/workflow/set-flag" not in paths
    assert "/projects/{project_id}/workflow/reset" not in paths
    assert "post" in paths["/projects/{project_id}/workflow/confirm-correction"]
    assert "get" in paths["/projects/{project_id}/workflow"]


def test_asymmetry_endpoint_records_fact_for_version():
    p = Project(landmarks=LANDMARKS)
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=70.0)
    mesh.metadata["file_type"] = "stl"

    with use_db(p.db), patch("app.api.geometry._load_mesh", return_value=mesh):
        client = TestClient(app)
        resp = client.post(
            "/geometry/asymmetry-map",
            json={"scan_id": p.scan_id, "version_id": p.root},
        )
        facts = client.get(f"/projects/{p.id}/workflow")

    assert resp.status_code == 200, resp.text
    assert facts.status_code == 200, facts.text
    assert facts.json()["asymmetry_calculated"] is True
    assert facts.json()["landmarks_confirmed"] is True


def test_confirm_correction_endpoint():
    p = Project(landmarks=LANDMARKS)
    with use_db(p.db):
        client = TestClient(app)
        blocked = client.post(f"/projects/{p.id}/workflow/confirm-correction")
        record_asymmetry(p.root, db=p.db)
        ok = client.post(f"/projects/{p.id}/workflow/confirm-correction")
    assert blocked.status_code == 422
    assert ok.status_code == 200 and ok.json()["correction_done"] is True
