"""
backend/app/services/mesh_loader.py

Единый сервис загрузки 3D-мешей (STL, OBJ, PLY):
1. Загрузка из локального файла (load_mesh) с проверкой формата и валидности Trimesh.
2. Скачивание скана из Supabase Storage во временный файл (download_scan_file_to_tempfile).
   Внешние HTTP(S)-адреса не скачиваются (SEC-04, защита от SSRF).
3. Полный цикл загрузки по scan_id (load_mesh_from_url).
"""

import os
import tempfile
from pathlib import Path
from typing import Union

import trimesh

from app.core.database import get_supabase

SUPPORTED_EXTENSIONS = {".stl", ".obj", ".ply"}


def load_mesh(filepath: Union[str, Path], process: bool = True) -> trimesh.Trimesh:
    """
    Загружает 3D mesh из локального STL, OBJ или PLY файла.

    Args:
        filepath: Путь к файлу.
        process: True — trimesh склеивает дубли вершин (порядок меняется).
                 False — вершины в порядке файла, как их видит viewer (GEO-03).
                 Формат файла сохраняется в mesh.metadata["file_type"].

    Returns:
        trimesh.Trimesh: Загруженный объект полигональной сетки.

    Raises:
        FileNotFoundError: Если файл не найден.
        ValueError: Если формат не поддерживается или меш невалиден.
    """
    path = Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"Файл не найден: {path}")

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Неподдерживаемый формат файла: {path.suffix}. "
            f"Поддерживаемые форматы: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    try:
        mesh = trimesh.load(str(path), force="mesh", process=process)
        if not isinstance(mesh, trimesh.Trimesh):
            raise ValueError(
                f"Не удалось загрузить действительный объект Trimesh из {path}"
            )
        mesh.metadata["file_type"] = path.suffix.lower().lstrip(".")
        return mesh
    except Exception as e:
        raise ValueError(f"Ошибка при загрузке файла {path}: {e}")


def download_scan_file_to_tempfile(file_url: str, db=None) -> str:
    """
    Скачивает файл скана из Supabase Storage бакета 'scan-files'
    во временный файл на диске и возвращает путь к нему.

    file_url — ключ объекта в бакете. Внешние URL отклоняются (SSRF).
    Вызывающая сторона несёт ответственность за удаление временного файла
    в блоке finally.
    """
    if "://" in file_url or file_url.startswith("/") or ".." in file_url:
        raise ValueError(
            "file_url должен быть ключом объекта в бакете scan-files, а не URL."
        )

    if db is None:
        db = get_supabase()

    file_bytes = db.storage.from_("scan-files").download(file_url)

    ext = os.path.splitext(file_url)[1] or ".stl"

    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
        tmp.write(file_bytes)
        return tmp.name


def load_mesh_from_url(scan_id: str, db=None, process: bool = True) -> trimesh.Trimesh:
    """
    Загружает mesh по scan_id: получает file_url из БД, скачивает файл
    во временный файл и возвращает trimesh.Trimesh.

    db — клиент пользователя (RLS): скан, недоступный пользователю, даёт
    ValueError («не найден»). Файл скачивается service-role клиентом уже
    после этой проверки.
    process — см. load_mesh.
    """
    lookup_db = db if db is not None else get_supabase()
    response = (
        lookup_db.table("scans")
        .select("file_url")
        .eq("id", str(scan_id))
        .maybe_single()
        .execute()
    )

    if response is None or not response.data or not response.data.get("file_url"):
        raise ValueError(f"Скан с ID {scan_id} не найден или не имеет file_url.")

    tmp_path = download_scan_file_to_tempfile(
        response.data["file_url"], db=get_supabase()
    )
    try:
        return load_mesh(tmp_path, process=process)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def load_version_mesh(
    version_id: str, db=None, process: bool = True
) -> trimesh.Trimesh:
    """
    Загружает mesh версии проекта (GEO-04): операции идут по линейной истории
    версий, а не по исходному скану.

    db — клиент пользователя (RLS): версия, недоступная пользователю, даёт
    ValueError («не найдена»). Файл скачивается service-role клиентом после проверки.
    """
    lookup_db = db if db is not None else get_supabase()
    response = (
        lookup_db.table("project_versions")
        .select("mesh_url")
        .eq("id", str(version_id))
        .maybe_single()
        .execute()
    )
    if response is None or not response.data or not response.data.get("mesh_url"):
        raise ValueError(f"Версия проекта с ID {version_id} не найдена.")

    tmp_path = download_scan_file_to_tempfile(
        response.data["mesh_url"], db=get_supabase()
    )
    try:
        return load_mesh(tmp_path, process=process)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
