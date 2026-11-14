"""
backend/app/services/workflow.py

Шаги мастера краниального шлема. Состояние принадлежит серверу (BL-01/02).

Шаги:
  1 — Скан      (всегда доступен)
  2 — Метки     (всегда доступен; возврат с шага 4+ требует подтверждения)
  3 — Анализ    (у рабочей версии есть три ориентира)
  4 — Коррекция (сервер рассчитал карту асимметрии для текущих ориентиров)
  5 — Оболочка  (коррекция подтверждена для текущей рабочей версии)
  6 — Экспорт   (оболочка построена — операции пока нет, решение Q9)

Признаки готовности — не флаги клиента, а факты, которые записывает сервер
в projects.workflow_state как побочный эффект настоящих операций:
  workflow_state.asymmetry  = {"version_id", "landmarks"} — после asymmetry-map;
  workflow_state.correction = {"version_id"}              — после confirm-correction.
Факт действителен, пока совпадает с текущим состоянием: смена ориентиров
(или их перевод в другие единицы) снимает «асимметрию», новая версия снимает
«коррекцию». Сбрасывать флаги вручную не нужно.

Шаг сохраняет сам check_step_transition — клиент не может выставить шаг.
"""

import hashlib
import json
from typing import Any, Optional
from uuid import UUID

from app.core.database import get_supabase
from app.services.versioning import get_version_landmarks, get_working_version

# ─── Константы шагов ──────────────────────────────────────────────────────────

STEP_SCAN = 1
STEP_LANDMARKS = 2
STEP_ANALYSIS = 3
STEP_CORRECTION = 4
STEP_SHELL = 5
STEP_EXPORT = 6

STEP_NAMES = {
    1: "Скан",
    2: "Метки",
    3: "Анализ",
    4: "Коррекция",
    5: "Оболочка",
    6: "Экспорт",
}

# Ключи признаков готовности (ответ GET /projects/{id}/workflow)
KEY_LANDMARKS_DONE = "landmarks_confirmed"
KEY_ASYMMETRY_DONE = "asymmetry_calculated"
KEY_CORRECTION_DONE = "correction_done"
KEY_SHELL_DONE = "shell_done"

LANDMARK_FIELDS = ("nasion", "tragus_left", "tragus_right")


class StepBlockedError(Exception):
    """Переход на шаг заблокирован. Содержит русское сообщение и номер блокирующего шага."""

    def __init__(self, message: str, blocked_by_step: int) -> None:
        super().__init__(message)
        self.message = message
        self.blocked_by_step = blocked_by_step


# ─── Вспомогательные функции ──────────────────────────────────────────────────


def _get_project(db: Any, project_id: UUID | str) -> dict:
    """Возвращает запись проекта или {} (не найден / недоступен по RLS)."""
    resp = (
        db.table("projects")
        .select("id, scan_id, workflow_state, current_step")
        .eq("id", str(project_id))
        .maybe_single()
        .execute()
    )
    return (resp.data if resp is not None else None) or {}


def _landmarks_fingerprint(landmarks: Optional[dict]) -> Optional[str]:
    """Отпечаток набора ориентиров; None, если какой-то точки нет."""
    if not landmarks or not all(landmarks.get(f) for f in LANDMARK_FIELDS):
        return None
    points = [[round(float(c), 6) for c in landmarks[f]] for f in LANDMARK_FIELDS]
    return hashlib.sha256(json.dumps(points).encode()).hexdigest()


def _save_state(db: Any, project_id: str, state: dict) -> None:
    db.table("projects").update({"workflow_state": state}).eq(
        "id", project_id
    ).execute()


def _current(
    db: Any, project_id: UUID | str
) -> tuple[dict, Optional[dict], Optional[str]]:
    """(проект, рабочая версия, отпечаток её ориентиров)."""
    project = _get_project(db, project_id)
    if not project:
        return {}, None, None
    working = get_working_version(str(project_id), db=db)
    fingerprint = None
    if working:
        fingerprint = _landmarks_fingerprint(
            get_version_landmarks(working["id"], db=db)
        )
    return project, working, fingerprint


def _facts(state: dict, working: Optional[dict], fingerprint: Optional[str]) -> dict:
    asymmetry = state.get("asymmetry") or {}
    correction = state.get("correction") or {}
    asymmetry_done = (
        fingerprint is not None and asymmetry.get("landmarks") == fingerprint
    )
    correction_done = (
        asymmetry_done
        and working is not None
        and correction.get("version_id") == working["id"]
    )
    return {
        KEY_LANDMARKS_DONE: fingerprint is not None,
        KEY_ASYMMETRY_DONE: asymmetry_done,
        KEY_CORRECTION_DONE: correction_done,
        KEY_SHELL_DONE: False,  # операции построения оболочки пока нет (Q9)
    }


# ─── Публичный API сервиса ─────────────────────────────────────────────────────


def get_workflow_facts(project_id: UUID | str, db: Optional[Any] = None) -> dict:
    """Признаки готовности шагов + текущий шаг. ValueError, если проект не найден."""
    supabase = db or get_supabase()
    project, working, fingerprint = _current(supabase, project_id)
    if not project:
        raise ValueError(f"Проект {project_id} не найден.")
    facts = _facts(project.get("workflow_state") or {}, working, fingerprint)
    facts["current_step"] = project.get("current_step") or STEP_SCAN
    facts["working_version_id"] = working["id"] if working else None
    return facts


def record_asymmetry(version_id: str, db: Optional[Any] = None) -> None:
    """
    Записывает факт расчёта карты асимметрии для версии (вызывает asymmetry-map).
    Факт относится к набору ориентиров версии: при их смене он недействителен.
    """
    supabase = db or get_supabase()
    version = (
        supabase.table("project_versions")
        .select("id, project_id")
        .eq("id", str(version_id))
        .maybe_single()
        .execute()
    )
    if version is None or not version.data:
        raise ValueError(f"Версия проекта с id={version_id} не найдена.")
    project_id = str(version.data["project_id"])

    fingerprint = _landmarks_fingerprint(
        get_version_landmarks(str(version_id), db=supabase)
    )
    if fingerprint is None:
        return
    project = _get_project(supabase, project_id)
    state = dict(project.get("workflow_state") or {})
    state["asymmetry"] = {"version_id": str(version_id), "landmarks": fingerprint}
    _save_state(supabase, project_id, state)


def confirm_correction(project_id: UUID | str, db: Optional[Any] = None) -> dict:
    """
    Пользователь подтверждает коррекцию рабочей версии. Требует действующей
    карты асимметрии. Новая правка (новая версия) снимает подтверждение.
    Возвращает признаки готовности.
    """
    supabase = db or get_supabase()
    project, working, fingerprint = _current(supabase, project_id)
    if not project:
        raise StepBlockedError(f"Проект {project_id} не найден.", blocked_by_step=0)

    state = dict(project.get("workflow_state") or {})
    if not _facts(state, working, fingerprint)[KEY_ASYMMETRY_DONE]:
        raise StepBlockedError(
            "Подтвердить коррекцию можно после расчёта карты асимметрии "
            "для текущих ориентиров. Перейдите к шагу «Анализ».",
            blocked_by_step=STEP_ANALYSIS,
        )
    state["correction"] = {"version_id": working["id"]}
    _save_state(supabase, str(project_id), state)
    return _facts(state, working, fingerprint)


def check_step_transition(
    project_id: UUID | str,
    target_step: int,
    db: Optional[Any] = None,
    confirmed: bool = False,
) -> dict:
    """
    Проверяет переход на target_step и, если он разрешён, сохраняет шаг.

    Бросает StepBlockedError, если не выполнено условие шага.
    Если переход требует подтверждения (возврат к меткам после анализа/коррекции)
    и confirmed=False — шаг не меняется, возвращается requires_confirmation=True.
    """
    if target_step < STEP_SCAN or target_step > STEP_EXPORT:
        raise StepBlockedError(
            f"Недопустимый шаг: {target_step}. Допустимые значения: 1–6.",
            blocked_by_step=0,
        )

    supabase = db or get_supabase()
    project, working, fingerprint = _current(supabase, project_id)
    if not project:
        raise StepBlockedError(f"Проект {project_id} не найден.", blocked_by_step=0)

    current_step: int = project.get("current_step") or STEP_SCAN
    facts = _facts(project.get("workflow_state") or {}, working, fingerprint)

    # ── Условия переходов вперёд ──────────────────────────────────────────────
    if target_step >= STEP_ANALYSIS and not facts[KEY_LANDMARKS_DONE]:
        raise StepBlockedError(
            "Для перехода к анализу необходимо расставить три анатомических "
            "ориентира: насион и оба козелка ушных раковин. "
            "Перейдите к шагу «Метки» и сохраните все три точки.",
            blocked_by_step=STEP_LANDMARKS,
        )
    if target_step >= STEP_CORRECTION and not facts[KEY_ASYMMETRY_DONE]:
        raise StepBlockedError(
            "Для перехода к коррекции необходимо рассчитать карту асимметрии "
            "для текущих ориентиров. Перейдите к шагу «Анализ».",
            blocked_by_step=STEP_ANALYSIS,
        )
    if target_step >= STEP_SHELL and not facts[KEY_CORRECTION_DONE]:
        raise StepBlockedError(
            "Для построения оболочки необходимо подтвердить коррекцию текущей "
            "версии. Перейдите к шагу «Коррекция».",
            blocked_by_step=STEP_CORRECTION,
        )
    if target_step >= STEP_EXPORT and not facts[KEY_SHELL_DONE]:
        raise StepBlockedError(
            "Для экспорта необходимо построить оболочку шлема. "
            "Перейдите к шагу «Оболочка».",
            blocked_by_step=STEP_SHELL,
        )

    # ── Возврат к меткам после анализа/коррекции ──────────────────────────────
    requires_confirmation = (
        target_step == STEP_LANDMARKS
        and current_step >= STEP_CORRECTION
        and (facts[KEY_ASYMMETRY_DONE] or facts[KEY_CORRECTION_DONE])
    )
    confirmation_message: Optional[str] = None
    if requires_confirmation and not confirmed:
        confirmation_message = (
            "Изменение анатомических ориентиров сделает недействительными "
            "рассчитанную карту асимметрии и подтверждённую коррекцию. Продолжить?"
        )
        return {
            "allowed": True,
            "target_step": target_step,
            "current_step": current_step,
            "blocked_by_step": None,
            "message": None,
            "requires_confirmation": True,
            "confirmation_message": confirmation_message,
        }

    supabase.table("projects").update({"current_step": target_step}).eq(
        "id", str(project_id)
    ).execute()

    return {
        "allowed": True,
        "target_step": target_step,
        "current_step": target_step,
        "blocked_by_step": None,
        "message": None,
        "requires_confirmation": False,
        "confirmation_message": None,
    }
