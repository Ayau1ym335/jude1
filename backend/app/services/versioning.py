"""
backend/app/services/versioning.py

Версии проекта: линейная история (решение Q7). Каждая версия — mesh в Storage
и снимок ориентиров, зон и линий обрезки, унаследованный от родителя (DB-13).

Таблица project_versions:
    id, project_id, parent_version_id, mesh_url, author_type, author_id, created_at
"""

import uuid
from typing import Any

import trimesh

from app.core.database import get_supabase
from app.core.exceptions import NotFoundError, UpstreamError

MESH_STORAGE_BUCKET = "scan-files"  # bucket, куда загружаем обработанные mesh
PROCESSED_MESH_PREFIX = "processed"  # префикс пути внутри bucket

LANDMARK_FIELDS = ("nasion", "tragus_left", "tragus_right")


def scale_points(points: Any, scale: float) -> Any:
    """
    Масштабирует точку [x, y, z] или список точек; None остаётся None.
    Используется при переводе единиц снимка версии (например, м → мм).
    """
    if points is None:
        return None
    if points and isinstance(points[0], (list, tuple)):
        return [[float(c) * scale for c in p] for p in points]
    return [float(c) * scale for c in points]


def save_mesh_as_new_version(
    mesh: trimesh.Trimesh,
    parent_version_id: str,
    author_type: str = "human",
    db=None,
    coordinate_scale: float = 1.0,
    author_id: str | None = None,
) -> str:
    """
    Сохраняет mesh как новую версию проекта и переносит в неё снимок родителя.
    Возвращает storage path сохранённого файла (mesh_url в project_versions).

    Parameters
    ----------
    mesh : trimesh.Trimesh
        Новая геометрия версии.
    parent_version_id : str
        UUID родительской версии проекта.
    author_type : str
        Тип автора версии: "algorithm" | "human".
    db :
        Клиент пользователя (RLS). Родительская версия ищется через него,
        поэтому чужую версию продлить нельзя. Загрузка в Storage, вставка версии
        и копирование снимка выполняются service-role клиентом после этой проверки.
    coordinate_scale : float
        Множитель координат новой версии относительно родителя (перевод единиц).
        Ориентиры и линии обрезки масштабируются; зоны при scale != 1 не
        переносятся (их границы заданы в мм) — их нужно построить заново.
    author_id : str | None
        Пользователь, создавший версию.

    Raises
    ------
    ValueError    — родительская версия не найдена (или недоступна по RLS).
    RuntimeError  — ошибка Storage или БД; частично созданная версия удаляется.
    """
    lookup_db = db if db is not None else get_supabase()
    db = get_supabase()

    # ── Шаг 1: Получить project_id из родительской версии ────────────────────
    version_resp = (
        lookup_db.table("project_versions")
        .select("id, project_id")
        .eq("id", parent_version_id)
        .maybe_single()
        .execute()
    )
    if version_resp is None or version_resp.data is None:
        raise ValueError(f"Родительская версия с id={parent_version_id} не найдена.")
    project_id = version_resp.data["project_id"]

    # ── Шаг 2: Экспортировать mesh в STL-байты ───────────────────────────────
    new_version_id = str(uuid.uuid4())
    storage_path = f"{PROCESSED_MESH_PREFIX}/{project_id}/{new_version_id}.stl"
    stl_bytes = mesh.export(file_type="stl")

    # ── Шаг 3: Загрузить в Supabase Storage ──────────────────────────────────
    try:
        db.storage.from_(MESH_STORAGE_BUCKET).upload(
            path=storage_path,
            file=stl_bytes,
            file_options={"x-upsert": "true"},
        )
    except Exception as exc:
        raise RuntimeError(
            f"Ошибка загрузки mesh в Storage ({storage_path}): {exc}"
        ) from exc

    # ── Шаг 4: Запись версии и снимка; при ошибке — откат ────────────────────
    record = {
        "id": new_version_id,
        "project_id": project_id,
        "parent_version_id": parent_version_id,
        "mesh_url": storage_path,
        "author_type": author_type,
    }
    if author_id is not None:
        record["author_id"] = str(author_id)

    version_inserted = False
    try:
        insert_resp = db.table("project_versions").insert(record).execute()
        if not insert_resp.data:
            raise RuntimeError(
                "Supabase вернул пустой ответ при создании записи версии."
            )
        version_inserted = True
        _copy_snapshot(db, parent_version_id, new_version_id, coordinate_scale)
    except Exception as exc:
        _rollback_version(db, new_version_id, storage_path, version_inserted)
        raise RuntimeError(f"Ошибка создания версии проекта: {exc}") from exc

    return storage_path


def _copy_snapshot(db: Any, parent_id: str, new_id: str, scale: float) -> None:
    """Переносит ориентиры, зоны и линии обрезки родителя в новую версию."""
    landmarks = (
        db.table("head_landmarks").select("*").eq("version_id", parent_id).execute()
    )
    for row in (landmarks.data if landmarks is not None else None) or []:
        copy = {
            "scan_id": row["scan_id"],
            "version_id": new_id,
            "source": row.get("source", "manual"),
        }
        for field in LANDMARK_FIELDS:
            copy[field] = scale_points(row.get(field), scale)
        db.table("head_landmarks").insert(copy).execute()

    if scale == 1.0:
        zones = db.table("head_zones").select("*").eq("version_id", parent_id).execute()
        for row in (zones.data if zones is not None else None) or []:
            db.table("head_zones").insert(
                {
                    "project_id": row["project_id"],
                    "version_id": new_id,
                    "name": row["name"],
                    "type": row["type"],
                    "definition": row["definition"],
                    "color": row.get("color"),
                }
            ).execute()

    lines = db.table("trim_lines").select("*").eq("version_id", parent_id).execute()
    for row in (lines.data if lines is not None else None) or []:
        geometry = row.get("geometry_data") or {}
        db.table("trim_lines").insert(
            {
                "version_id": new_id,
                "line_type": row["line_type"],
                "geometry_data": {
                    "anchor_points": scale_points(geometry.get("anchor_points"), scale),
                    "curve_points": scale_points(geometry.get("curve_points"), scale),
                },
            }
        ).execute()


def _rollback_version(
    db: Any, version_id: str, storage_path: str, version_inserted: bool
) -> None:
    """Удаляет частично созданную версию: строки снимка, запись версии и файл."""
    if version_inserted:
        for table in ("trim_lines", "head_zones", "head_landmarks"):
            db.table(table).delete().eq("version_id", version_id).execute()
        db.table("project_versions").delete().eq("id", version_id).execute()
    db.storage.from_(MESH_STORAGE_BUCKET).remove([storage_path])


def get_working_version(project_id: str, db=None) -> dict | None:
    """
    Рабочая версия проекта — последняя по времени создания (линейная история, Q7).

    db — клиент пользователя (RLS). None, если у проекта нет версий.
    """
    client = db if db is not None else get_supabase()
    response = (
        client.table("project_versions")
        .select("*")
        .eq("project_id", str(project_id))
        .execute()
    )
    rows = (response.data if response is not None else None) or []
    if not rows:
        return None
    return max(rows, key=lambda row: row.get("created_at") or "")


def get_version_landmarks(version_id: str, db=None) -> dict | None:
    """Снимок ориентиров версии или None, если метки не расставлены."""
    client = db if db is not None else get_supabase()
    resp = (
        client.table("head_landmarks")
        .select("nasion, tragus_left, tragus_right")
        .eq("version_id", str(version_id))
        .maybe_single()
        .execute()
    )
    return resp.data if resp is not None else None


def find_version_mesh_key(project_id: Any, version_id: Any, db: Any) -> str:
    """Ключ mesh версии в Storage; чужая или неверная версия (RLS) — «не найдена»."""
    resp = (
        db.table("project_versions")
        .select("mesh_url")
        .eq("id", str(version_id))
        .eq("project_id", str(project_id))
        .maybe_single()
        .execute()
    )
    if resp is None or not resp.data:
        raise NotFoundError(f"Версия {version_id} проекта {project_id} не найдена.")
    return resp.data["mesh_url"]


def sign_mesh_url(mesh_key: str, ttl_seconds: int) -> str:
    """
    Подписанная ссылка на mesh. Вызывать после проверки доступа через RLS:
    подписывает service role, производные mesh недоступны пользователям напрямую.
    """
    signed = (
        get_supabase()
        .storage.from_(MESH_STORAGE_BUCKET)
        .create_signed_url(mesh_key, ttl_seconds)
    )
    url = signed.get("signedURL") or signed.get("signedUrl")
    if not url:
        raise UpstreamError("Хранилище не вернуло ссылку на файл версии.")
    return url
