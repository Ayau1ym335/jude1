"""
backend/app/api/workflow.py

Шаги мастера шлема. Состояние принадлежит серверу (BL-01/02).

GET  /projects/{project_id}/workflow
    — признаки готовности шагов (из фактов) и текущий шаг
POST /projects/{project_id}/workflow/check-step
    — проверить и выполнить переход на target_step (шаг сохраняет сервер)
POST /projects/{project_id}/workflow/confirm-correction
    — подтвердить коррекцию рабочей версии (после расчёта асимметрии)

Флаги клиентом не выставляются: «асимметрия» записывается эндпоинтом
POST /geometry/asymmetry-map, недействительные факты отбрасываются сами
(см. app/services/workflow.py).

Правило Jude:
Эндпоинты только принимают запрос, вызывают сервис и возвращают ответ.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from supabase import Client

from app.core.auth import get_current_user, get_user_db
from app.services.workflow import (
    StepBlockedError,
    check_step_transition,
    confirm_correction,
    get_workflow_facts,
)

router = APIRouter(
    prefix="/projects",
    tags=["workflow"],
    dependencies=[Depends(get_current_user)],
)


# ─── Схемы запросов/ответов ────────────────────────────────────────────────────


class CheckStepRequest(BaseModel):
    target_step: int = Field(
        ..., ge=1, le=6, description="Шаг, на который хочет перейти пользователь."
    )
    confirmed: bool = Field(
        default=False,
        description=(
            "True — пользователь подтвердил, что смена меток сделает недействительными "
            "карту асимметрии и подтверждённую коррекцию."
        ),
    )


class CheckStepResponse(BaseModel):
    allowed: bool
    target_step: int
    current_step: int
    blocked_by_step: int | None = None
    message: str | None = None
    requires_confirmation: bool = False
    confirmation_message: str | None = None


class WorkflowFacts(BaseModel):
    current_step: int
    working_version_id: str | None = None
    landmarks_confirmed: bool
    asymmetry_calculated: bool
    correction_done: bool
    shell_done: bool


def _blocked(exc: StepBlockedError, target_step: int | None = None) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "allowed": False,
            "target_step": target_step,
            "blocked_by_step": exc.blocked_by_step,
            "message": exc.message,
        },
    )


# ─── Эндпоинты ─────────────────────────────────────────────────────────────────


@router.get(
    "/{project_id}/workflow",
    response_model=WorkflowFacts,
    summary="Признаки готовности шагов мастера шлема",
)
def get_workflow(project_id: UUID, db: Client = Depends(get_user_db)) -> WorkflowFacts:
    try:
        facts = get_workflow_facts(project_id, db=db)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return WorkflowFacts(**facts)


@router.post(
    "/{project_id}/workflow/check-step",
    response_model=CheckStepResponse,
    summary="Проверить и выполнить переход на шаг мастера шлема",
)
def check_step(
    project_id: UUID,
    body: CheckStepRequest,
    db: Client = Depends(get_user_db),
) -> CheckStepResponse:
    """
    - **Заблокировано** (HTTP 422): не выполнено условие шага; ответ содержит
      `blocked_by_step` и `message`.
    - **Требует подтверждения** (HTTP 200, `requires_confirmation=True`):
      шаг не изменён; повторите запрос с `confirmed=True`.
    - **Выполнено** (HTTP 200): шаг сохранён на сервере, `current_step = target_step`.
    """
    try:
        result = check_step_transition(
            project_id=project_id,
            target_step=body.target_step,
            db=db,
            confirmed=body.confirmed,
        )
    except StepBlockedError as exc:
        raise _blocked(exc, body.target_step)
    return CheckStepResponse(**result)


@router.post(
    "/{project_id}/workflow/confirm-correction",
    response_model=WorkflowFacts,
    summary="Подтвердить коррекцию рабочей версии",
)
def confirm_correction_endpoint(
    project_id: UUID, db: Client = Depends(get_user_db)
) -> WorkflowFacts:
    """HTTP 422, если карта асимметрии для текущих ориентиров не рассчитана."""
    try:
        confirm_correction(project_id, db=db)
        facts = get_workflow_facts(project_id, db=db)
    except StepBlockedError as exc:
        raise _blocked(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return WorkflowFacts(**facts)
