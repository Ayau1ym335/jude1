"""
Интеграционные тесты на локальном Supabase (TEST-02, TEST-05).

Запуск (Docker):
    supabase start            # из корня репозитория — применяет все миграции
    cd backend
    SUPABASE_DB_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres \\
        pytest tests/integration -q

Без SUPABASE_DB_URL тесты пропускаются — обычный `pytest tests/` их не требует.
Каждый тест работает в транзакции, которая откатывается, — база остаётся чистой.
"""

from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass

import pytest

DB_URL = os.environ.get("SUPABASE_DB_URL")


def pytest_collection_modifyitems(config, items):
    if DB_URL:
        return
    skip = pytest.mark.skip(
        reason="SUPABASE_DB_URL не задан (нужен локальный Supabase)"
    )
    for item in items:
        if "integration" in item.nodeid.replace("\\", "/").split("/"):
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def audit_log_in_memory():
    """Отменяет in-memory журнал из tests/conftest.py: здесь — настоящая база."""
    yield None


@pytest.fixture
def pg():
    import psycopg

    conn = psycopg.connect(DB_URL, autocommit=False)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


@contextmanager
def as_user(conn, user_id: uuid.UUID | None):
    """
    Выполнять запросы так, как их выполняет PostgREST для этого JWT.
    Блок идёт в savepoint: ошибка доступа откатывает только его, не весь тест.
    """
    role = "anon" if user_id is None else "authenticated"
    claims = {"role": role} if user_id is None else {"sub": str(user_id), "role": role}
    conn.execute("savepoint as_user")
    conn.execute(f"set local role {role}")
    conn.execute(
        "select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),)
    )
    try:
        yield conn
    except Exception:
        conn.execute("rollback to savepoint as_user")
        raise
    conn.execute("reset role")
    conn.execute("release savepoint as_user")


def unchanged(conn, user_id: uuid.UUID | None, sql: str, params: tuple = ()) -> bool:
    """Запрос пользователя ничего не изменил: нет прав (42501) или RLS скрыл строки."""
    import psycopg

    try:
        with as_user(conn, user_id):
            return conn.execute(sql, params).rowcount == 0
    except psycopg.errors.InsufficientPrivilege:
        return True


def rejected(conn, user_id: uuid.UUID | None, sql: str, params: tuple = ()) -> bool:
    """Вставка пользователя отклонена (нет прав или нарушение политики RLS)."""
    import psycopg

    try:
        with as_user(conn, user_id):
            conn.execute(sql, params)
    except psycopg.errors.InsufficientPrivilege:
        return True
    return False


def visible(conn, table: str, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    rows = conn.execute(
        f"select id from public.{table} where id = any(%s)", (ids,)
    ).fetchall()
    return {r[0] for r in rows}


@dataclass
class Tenant:
    clinic: uuid.UUID
    technician: uuid.UUID
    admin: uuid.UUID
    patient: uuid.UUID
    scan: uuid.UUID
    project: uuid.UUID
    version: uuid.UUID
    trim_line: uuid.UUID
    measurement: uuid.UUID
    landmarks: uuid.UUID
    zone: uuid.UUID
    audit_event: uuid.UUID

    def row_id(self, table: str) -> uuid.UUID:
        return {
            "clinics": self.clinic,
            "patients": self.patient,
            "scans": self.scan,
            "projects": self.project,
            "project_versions": self.version,
            "trim_lines": self.trim_line,
            "head_measurements": self.measurement,
            "head_landmarks": self.landmarks,
            "head_zones": self.zone,
            "audit_events": self.audit_event,
        }[table]


def _user(conn, role: str, clinic: uuid.UUID) -> uuid.UUID:
    uid = uuid.uuid4()
    conn.execute(
        "insert into auth.users (id, instance_id, aud, role, email) "
        "values (%s, '00000000-0000-0000-0000-000000000000', 'authenticated', "
        "'authenticated', %s)",
        (uid, f"{uid}@example.test"),
    )
    conn.execute(
        "insert into public.user_profiles (user_id, clinic_id, role) values (%s, %s, %s)",
        (uid, clinic, role),
    )
    return uid


def _one(conn, sql: str, params: tuple) -> uuid.UUID:
    return conn.execute(sql + " returning id", params).fetchone()[0]


def make_tenant(conn, name: str) -> Tenant:
    """Клиника с полным набором данных пациента (вставка от postgres, RLS не действует)."""
    clinic = _one(conn, "insert into clinics (name) values (%s)", (name,))
    technician = _user(conn, "technician", clinic)
    admin = _user(conn, "clinic_admin", clinic)
    patient = _one(
        conn,
        "insert into patients (clinic_id, anonymized_identifier) values (%s, %s)",
        (clinic, f"SYN-{uuid.uuid4().hex[:8]}"),
    )
    file_url = f"clinics/{clinic}/patients/{patient}/head.stl"
    scan = _one(
        conn,
        "insert into scans (patient_id, file_url, file_format, scan_source, "
        "validation_status) values (%s, %s, 'stl', 'structured_light', 'valid')",
        (patient, file_url),
    )
    project = _one(
        conn,
        "insert into projects (patient_id, scan_id) values (%s, %s)",
        (patient, scan),
    )
    version = _one(
        conn,
        "insert into project_versions (project_id, mesh_url, author_type) "
        "values (%s, %s, 'human')",
        (project, file_url),
    )
    trim_line = _one(
        conn,
        "insert into trim_lines (version_id, line_type, geometry_data) "
        "values (%s, 'forehead', '{}'::jsonb)",
        (version,),
    )
    measurement = _one(
        conn,
        "insert into head_measurements (scan_id, patient_id, version_id, cvai_percent) "
        "values (%s, %s, %s, 3.1)",
        (scan, patient, version),
    )
    landmarks = _one(
        conn,
        "insert into head_landmarks (scan_id, version_id, nasion, tragus_left, "
        "tragus_right) values (%s, %s, '[0,75,0]', '[-60,0,0]', '[60,0,0]')",
        (scan, version),
    )
    zone = _one(
        conn,
        "insert into head_zones (project_id, version_id, name, type, definition) "
        "values (%s, %s, 'occiput', 'sector', '{}'::jsonb)",
        (project, version),
    )
    audit_event = _one(
        conn,
        "insert into audit_events (user_id, clinic_id, action, entity, entity_id) "
        "values (%s, %s, 'read', 'patient', %s)",
        (technician, clinic, patient),
    )
    conn.execute(
        "insert into storage.objects (bucket_id, name) values ('scan-files', %s)",
        (file_url,),
    )
    return Tenant(
        clinic,
        technician,
        admin,
        patient,
        scan,
        project,
        version,
        trim_line,
        measurement,
        landmarks,
        zone,
        audit_event,
    )


@pytest.fixture
def tenants(pg) -> tuple[Tenant, Tenant]:
    return make_tenant(pg, "Clinic A (synthetic)"), make_tenant(
        pg, "Clinic B (synthetic)"
    )
