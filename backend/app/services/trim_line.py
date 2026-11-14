"""
backend/app/services/trim_line.py

Линии обрезки шлема, привязанные к версии проекта.
geometry_data хранится как JSONB: {anchor_points: [...], curve_points: [...]}.
"""

from typing import Any
from uuid import UUID

from app.core.exceptions import NotFoundError, UpstreamError
from app.schemas.trim_line import TrimLineCreate, TrimLineRead

TABLE = "trim_lines"


def save_trim_line_service(payload: TrimLineCreate, db: Any) -> TrimLineRead:
    version_resp = (
        db.table("project_versions")
        .select("id")
        .eq("id", str(payload.version_id))
        .maybe_single()
        .execute()
    )
    if version_resp is None or version_resp.data is None:
        raise NotFoundError(f"Версия проекта с id={payload.version_id} не найдена.")

    data = {
        "version_id": str(payload.version_id),
        "line_type": payload.line_type,
        "geometry_data": {
            "anchor_points": payload.anchor_points,
            "curve_points": payload.curve_points,
        },
    }

    try:
        response = db.table(TABLE).insert(data).execute()
    except Exception as exc:
        raise UpstreamError(str(exc))

    if not response.data:
        raise UpstreamError(
            "Supabase вернул пустой ответ при сохранении линии обрезки."
        )
    return TrimLineRead(**response.data[0])


def list_trim_lines_service(version_id: UUID, db: Any) -> list[TrimLineRead]:
    """Линии версии (пустой список, если ещё не размечены)."""
    try:
        response = (
            db.table(TABLE)
            .select("*")
            .eq("version_id", str(version_id))
            .order("created_at")
            .execute()
        )
    except Exception as exc:
        raise UpstreamError(str(exc))
    return [TrimLineRead(**row) for row in response.data]
