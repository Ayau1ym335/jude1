"""
backend/app/services/landmark.py

Анатомические ориентиры головы. Принадлежат версии проекта (снимок версии,
решение Q7, DB-13); записи уровня скана (до перехода на версии) — только чтение.
"""

from typing import Any
from uuid import UUID

from app.core.exceptions import NotFoundError, UpstreamError
from app.schemas.landmark import LandmarkRead, LandmarkUpsert

TABLE = "head_landmarks"


def scan_of_version(db: Any, version_id: str) -> str:
    """scan_id проекта, которому принадлежит версия; недоступная (RLS) — «не найдена»."""
    version = (
        db.table("project_versions")
        .select("id, project_id")
        .eq("id", version_id)
        .maybe_single()
        .execute()
    )
    if version is None or not version.data:
        raise NotFoundError(f"Версия проекта с id={version_id} не найдена.")
    project = (
        db.table("projects")
        .select("scan_id")
        .eq("id", version.data["project_id"])
        .maybe_single()
        .execute()
    )
    if project is None or not project.data:
        raise NotFoundError(f"Проект версии {version_id} не найден.")
    return str(project.data["scan_id"])


def upsert_version_landmarks_service(
    version_id: UUID, payload: LandmarkUpsert, db: Any
) -> LandmarkRead:
    """Одна запись на версию (UNIQUE version_id): повторный вызов обновляет её."""
    data = {
        "scan_id": scan_of_version(db, str(version_id)),
        "version_id": str(version_id),
        "nasion": payload.nasion,
        "tragus_left": payload.tragus_left,
        "tragus_right": payload.tragus_right,
        "source": payload.source,
    }

    try:
        resp = db.table(TABLE).upsert(data, on_conflict="version_id").execute()
    except Exception as exc:
        raise UpstreamError(f"Ошибка сохранения ориентиров: {exc}")

    if not resp.data:
        raise UpstreamError("Supabase вернул пустой ответ при сохранении ориентиров.")
    return LandmarkRead(**resp.data[0])


def get_version_landmarks_service(version_id: UUID, db: Any) -> LandmarkRead:
    resp = (
        db.table(TABLE)
        .select("*")
        .eq("version_id", str(version_id))
        .maybe_single()
        .execute()
    )
    if resp is None or resp.data is None:
        raise NotFoundError(f"Ориентиры для версии {version_id} ещё не расставлены.")
    return LandmarkRead(**resp.data)


def get_scan_landmarks_service(scan_id: UUID, db: Any) -> LandmarkRead:
    """Ориентиры, сохранённые до перехода на версии (version_id IS NULL)."""
    scan = (
        db.table("scans").select("id").eq("id", str(scan_id)).maybe_single().execute()
    )
    if scan is None or scan.data is None:
        raise NotFoundError(f"Скан с id={scan_id} не найден.")

    try:
        resp = (
            db.table(TABLE)
            .select("*")
            .eq("scan_id", str(scan_id))
            .is_("version_id", "null")
            .maybe_single()
            .execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))

    if resp is None or resp.data is None:
        raise NotFoundError(f"Ориентиры для скана {scan_id} ещё не расставлены.")
    return LandmarkRead(**resp.data)


def landmarks_for_calculation(
    db: Any, scan_id: str, version_id: str | None
) -> dict | None:
    """
    Ориентиры для расчёта: снимок версии, если она задана (Q7), иначе
    унаследованная запись скана. Через RLS: чужой скан или версия = «не найдены».
    """
    query = db.table(TABLE).select("nasion, tragus_left, tragus_right")
    if version_id:
        query = query.eq("version_id", version_id)
    else:
        query = query.eq("scan_id", scan_id).is_("version_id", "null")
    resp = query.maybe_single().execute()
    return resp.data if resp is not None else None
