"""
backend/scripts/seed_test_scan.py

Скрипт для разблокировки E2E-тестирования (GEO-002 в docs/blockers.md).

Создаёт синтетические данные, видимые под RLS (решение Q10: только синтетика):
1. Генерирует тестовый STL-файл (icosphere subdivisions=3) через trimesh
2. Создаёт тестовую клинику (или использует существующую)
3. Привязывает dev-пользователя к клинике (user_profiles) — иначе RLS скрывает данные
4. Создаёт пациента в этой клинике (существующему без клиники — назначает её)
5. Загружает STL в папку клиники: scan-files/clinics/<clinic_id>/patients/<patient_id>/<uuid>.stl
6. Создаёт запись скана, проект и первую версию проекта

Выводит итоговые IDs: scan_id, project_id, version_id — для использования в viewer.

Использование:
    cd backend
    python scripts/seed_test_scan.py --user-email dev@example.com

Если --user-email (или SEED_USER_EMAIL) не задан и в auth.users ровно один
пользователь, к клинике привязывается он.

Требования: .env.local должен содержать SUPABASE_URL и SUPABASE_SERVICE_KEY.
Скрипт работает с service key в обход RLS — никогда не запускайте его на production.
"""

import argparse
import io
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import trimesh

# Добавляем корень backend в sys.path
sys.path.insert(0, str(Path(__file__).parent.parent))

# ─── Конфигурация ────────────────────────────────────────────────────────────

BUCKET = "scan-files"
# Фиксированный UUID клиники-заглушки (создаём если нет)
CLINIC_ID = "00000000-0000-0000-0000-000000000001"
CLINIC_NAME = "Test Clinic (E2E)"
PATIENT_IDENTIFIER = "TEST-E2E-001"

SUPABASE_URL = ""
SERVICE_KEY = ""


def load_env() -> None:
    """Загружает .env.local вручную (без python-dotenv) и проверяет ключи."""
    global SUPABASE_URL, SERVICE_KEY
    env_path = Path(__file__).parent.parent / ".env.local"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, val = line.partition("=")
                os.environ.setdefault(key.strip(), val.strip())

    SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
    SERVICE_KEY = os.environ.get(
        "SUPABASE_SERVICE_KEY", os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    )
    if not SUPABASE_URL or not SERVICE_KEY:
        print("❌ SUPABASE_URL или SUPABASE_SERVICE_KEY не заданы в .env.local")
        sys.exit(1)


# ─── Supabase HTTP-клиент (service key, полный доступ) ───────────────────────


def sb_headers(prefer: str = "return=representation") -> dict:
    return {
        "apikey": SERVICE_KEY,
        "Authorization": f"Bearer {SERVICE_KEY}",
        "Content-Type": "application/json",
        "Prefer": prefer,
    }


def sb_get(path: str, params: dict | None = None) -> list:
    url = f"{SUPABASE_URL}/rest/v1/{path}"
    r = httpx.get(url, headers=sb_headers(), params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def sb_post(
    path: str, data: dict, params: dict | None = None, prefer: str | None = None
) -> list:
    url = f"{SUPABASE_URL}/rest/v1/{path}"
    headers = sb_headers(prefer) if prefer else sb_headers()
    r = httpx.post(url, headers=headers, json=data, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def sb_patch(path: str, data: dict, params: dict | None = None) -> list:
    url = f"{SUPABASE_URL}/rest/v1/{path}"
    r = httpx.patch(url, headers=sb_headers(), json=data, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def list_auth_users() -> list[dict]:
    r = httpx.get(
        f"{SUPABASE_URL}/auth/v1/admin/users",
        headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"},
        params={"page": 1, "per_page": 200},
        timeout=15,
    )
    r.raise_for_status()
    return r.json().get("users", [])


def storage_upload(
    path: str, file_bytes: bytes, content_type: str = "model/stl"
) -> str:
    """Загружает файл в Supabase Storage, возвращает путь."""
    url = f"{SUPABASE_URL}/storage/v1/object/{BUCKET}/{path}"
    headers = {
        "apikey": SERVICE_KEY,
        "Authorization": f"Bearer {SERVICE_KEY}",
        "Content-Type": content_type,
        "x-upsert": "true",  # перезаписать если уже есть
    }
    r = httpx.post(url, headers=headers, content=file_bytes, timeout=60)
    if r.status_code not in (200, 201):
        print(f"Storage error {r.status_code}: {r.text}")
        r.raise_for_status()
    body = r.json()
    # Supabase возвращает {"Key": "scan-files/<path>"}
    key = body.get("Key", f"{BUCKET}/{path}")
    stored = key[len(BUCKET) + 1 :] if key.startswith(f"{BUCKET}/") else path
    return stored


def scan_storage_path(clinic_id: str, patient_id: str) -> str:
    """Ключ объекта в папке клиники — тот же формат, что у страницы загрузки."""
    return f"clinics/{clinic_id}/patients/{patient_id}/{uuid.uuid4()}.stl"


# ─── Шаги ────────────────────────────────────────────────────────────────────


def step1_generate_stl() -> bytes:
    print("📐 Генерирую тестовый STL головы (icosphere subdivisions=3)...")
    mesh = trimesh.creation.icosphere(subdivisions=3)
    # Масштабируем до размеров головы младенца (~140 мм), чтобы bounds были реалистичны
    mesh.apply_scale(70.0)
    buf = io.BytesIO()
    mesh.export(buf, file_type="stl")
    data = buf.getvalue()
    print(
        f"   Сгенерировано {len(mesh.vertices)} вершин, {len(mesh.faces)} граней, {len(data) // 1024} КБ"
    )
    return data


def step2_ensure_clinic() -> str:
    """Проверяет наличие тестовой клиники, создаёт если нет. Ошибки не глотаются."""
    print(f"🏥 Проверяю клинику {CLINIC_ID}...")
    rows = sb_get("clinics", params={"id": f"eq.{CLINIC_ID}", "select": "id"})
    if rows:
        print("   Клиника уже существует.")
        return CLINIC_ID
    sb_post("clinics", {"id": CLINIC_ID, "name": CLINIC_NAME})
    print("   ✅ Клиника создана.")
    return CLINIC_ID


def step3_link_user(clinic_id: str, user_email: str | None) -> str | None:
    """
    Привязывает dev-пользователя к клинике (user_profiles), чтобы RLS показывал данные.
    Возвращает user_id или None, если пользователя выбрать не удалось.
    """
    users = list_auth_users()
    if user_email:
        matches = [
            u for u in users if (u.get("email") or "").lower() == user_email.lower()
        ]
        if not matches:
            print(f"   ⚠️  Пользователь {user_email} не найден в auth.users.")
            return None
        user = matches[0]
    elif len(users) == 1:
        user = users[0]
    else:
        print(
            "   ⚠️  Пользователь не выбран: укажите --user-email "
            f"(в auth.users {len(users)} пользователей). Данные будут невидимы под RLS."
        )
        return None

    print(f"🔗 Привязываю {user.get('email')} к клинике {clinic_id}...")
    sb_post(
        "user_profiles",
        {"user_id": user["id"], "clinic_id": clinic_id, "role": "technician"},
        params={"on_conflict": "user_id"},
        prefer="resolution=merge-duplicates,return=representation",
    )
    print("   ✅ Профиль пользователя связан с клиникой.")
    return user["id"]


def step4_ensure_patient(clinic_id: str) -> str:
    """Находит тестового пациента или создаёт его в клинике; без клиники — назначает её."""
    print(f"👤 Проверяю пациента {PATIENT_IDENTIFIER}...")
    rows = sb_get(
        "patients",
        params={
            "anonymized_identifier": f"eq.{PATIENT_IDENTIFIER}",
            "select": "id,clinic_id",
        },
    )
    if rows:
        patient = rows[0]
        if patient.get("clinic_id") is None:
            sb_patch(
                "patients",
                {"clinic_id": clinic_id},
                params={"id": f"eq.{patient['id']}"},
            )
            print(f"   Пациенту {patient['id']} назначена клиника {clinic_id}.")
        elif patient["clinic_id"] != clinic_id:
            raise SystemExit(
                f"❌ Пациент {PATIENT_IDENTIFIER} принадлежит другой клинике "
                f"({patient['clinic_id']}); измените PATIENT_IDENTIFIER."
            )
        else:
            print(f"   Пациент уже существует: {patient['id']}")
        return patient["id"]

    result = sb_post(
        "patients",
        {
            "clinic_id": clinic_id,
            "anonymized_identifier": PATIENT_IDENTIFIER,
            "side": "right",
        },
    )
    patient_id = result[0]["id"]
    print(f"   ✅ Пациент создан: {patient_id}")
    return patient_id


def step5_upload_stl(clinic_id: str, patient_id: str, stl_bytes: bytes) -> str:
    """Загружает STL в папку клиники в Supabase Storage."""
    path = scan_storage_path(clinic_id, patient_id)
    print(f"☁️  Загружаю STL в Storage: {BUCKET}/{path} ...")
    stored_path = storage_upload(path, stl_bytes)
    print(f"   ✅ Загружено: {stored_path}")
    return stored_path


def step6_create_scan(patient_id: str, file_url: str, uploaded_by: str | None) -> str:
    """Создаёт запись скана."""
    print("📋 Создаю запись скана...")
    record = {
        "patient_id": patient_id,
        "file_url": file_url,
        "file_format": "stl",
        "scan_source": "patient_direct",
        "validation_status": "valid",  # помечаем как valid сразу — тест ориентирован на геодезику
    }
    if uploaded_by:
        record["uploaded_by"] = uploaded_by

    result = sb_post("scans", record)
    scan_id = result[0]["id"]
    print(f"   ✅ Скан создан: {scan_id}")
    return scan_id


def step7_create_project(patient_id: str, scan_id: str) -> str:
    """Создаёт проект, привязанный к скану."""
    print("📁 Создаю проект краниального шлема...")
    result = sb_post(
        "projects",
        {
            "patient_id": patient_id,
            "scan_id": scan_id,
            "product_type": "cranial_helmet",
            # Колонка удаляется в P3 (решение Q12); до этого иначе подставится AFO-дефолт.
            "status": "in_progress",
        },
    )
    project_id = result[0]["id"]
    print(f"   ✅ Проект создан: {project_id}")
    return project_id


def step8_create_initial_version(
    project_id: str, file_url: str, author_id: str | None
) -> str:
    """Создаёт первую версию проекта (исходный скан) — нужна линиям обрезки и коррекции."""
    print("🗂  Создаю первую версию проекта...")
    record = {
        "project_id": project_id,
        "parent_version_id": None,
        "mesh_url": file_url,
        "author_type": "human",
    }
    if author_id:
        record["author_id"] = author_id
    result = sb_post("project_versions", record)
    version_id = result[0]["id"]
    print(f"   ✅ Версия создана: {version_id}")
    return version_id


# ─── Main ─────────────────────────────────────────────────────────────────────


def seed(user_email: str | None) -> dict:
    stl_bytes = step1_generate_stl()
    clinic_id = step2_ensure_clinic()
    user_id = step3_link_user(clinic_id, user_email)
    patient_id = step4_ensure_patient(clinic_id)
    file_url = step5_upload_stl(clinic_id, patient_id, stl_bytes)
    scan_id = step6_create_scan(patient_id, file_url, user_id)
    project_id = step7_create_project(patient_id, scan_id)
    version_id = step8_create_initial_version(project_id, file_url, user_id)
    return {
        "clinic_id": clinic_id,
        "user_id": user_id,
        "patient_id": patient_id,
        "scan_id": scan_id,
        "project_id": project_id,
        "version_id": version_id,
        "viewer_url": f"http://localhost:3000/projects/{project_id}/viewer",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Seed synthetic clinic-scoped test data."
    )
    parser.add_argument(
        "--user-email",
        default=os.environ.get("SEED_USER_EMAIL"),
        help="Dev user to attach to the test clinic (default: SEED_USER_EMAIL).",
    )
    args = parser.parse_args()
    load_env()

    print("=" * 60)
    print("  Seed Test Scan — E2E unblock script")
    print("=" * 60)
    print()

    out = seed(args.user_email)

    print()
    print("=" * 60)
    print("  ✅ ГОТОВО! Данные для тестирования:")
    print("=" * 60)
    for key in (
        "clinic_id",
        "user_id",
        "patient_id",
        "scan_id",
        "project_id",
        "version_id",
    ):
        print(f"  {key:<11} : {out[key]}")
    print()
    print(f"  Viewer URL  : {out['viewer_url']}")
    if out["user_id"] is None:
        print("\n  ⚠️  Пользователь не привязан к клинике — под RLS данные не видны.")
    print("=" * 60)

    # Сохраняем результат в файл для удобства
    out_path = Path(__file__).parent / "seed_result.json"
    out_path.write_text(json.dumps(out, indent=2))
    print(f"\n  Результат сохранён: {out_path}")


if __name__ == "__main__":
    main()
