"""
backend/tests/test_schema_consistency.py

DB-01..DB-04, SEC-03, SEC-11 (docs/audit/DATABASE_AND_SECURITY_AUDIT.md).

Сверяет значения, которые пишет код, с ограничениями в миграциях.
Это статическая проверка текста SQL: она ловит расхождение код ↔ миграции,
но не заменяет интеграционный прогон миграций на локальном Supabase (TEST-05).
"""

import re
from pathlib import Path
from typing import get_args

from app.schemas.landmark import LandmarkUpsert
from app.schemas.scan import ScanCreate
from app.schemas.trim_line import LineType

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _all_sql() -> str:
    return "\n".join(
        f.read_text(encoding="utf-8").lower() for f in sorted(MIGRATIONS.glob("*.sql"))
    )


def _last_check(constraint: str) -> str:
    """Тело последнего по порядку `add constraint <name> check (...)`."""
    matches = re.findall(
        rf"add constraint {constraint}\s+check\s*\((.*?)\);", _all_sql(), re.S
    )
    assert matches, f"ограничение {constraint} не найдено в миграциях"
    return matches[-1]


def test_scan_source_values_allowed_by_schema():
    allowed = _last_check("scans_scan_source_check")
    literal = ScanCreate.model_fields["scan_source"].annotation
    for value in get_args(literal):
        assert f"'{value}'" in allowed, f"scan_source '{value}' запрещён CHECK-ом"


def test_author_type_algorithm_allowed_by_schema():
    allowed = _last_check("project_versions_author_type_check")
    for value in ("human", "algorithm"):
        assert f"'{value}'" in allowed


def test_scan_preview_columns_exist():
    sql = _all_sql()
    for column in ("preview_mesh_url", "preview_face_count"):
        assert re.search(rf"add column if not exists {column}\b", sql), column


def test_head_landmarks_source_column_exists():
    assert "source" in LandmarkUpsert.model_fields
    assert re.search(
        r"alter table head_landmarks[^;]*add column if not exists source", _all_sql()
    )


def test_stray_permissive_landmark_policies_dropped():
    sql = _all_sql()
    for name in (
        "authenticated users can read landmarks",
        "authenticated users can upsert landmarks",
        "authenticated users can update landmarks",
    ):
        assert f'drop policy if exists "{name}"' in sql
    assert not (SCRIPTS / "migrate_head_landmarks.sql").exists()


def test_storage_policies_are_clinic_scoped():
    sql = _all_sql()
    assert 'drop policy if exists "authenticated users can read scan files"' in sql
    assert 'drop policy if exists "authenticated users can upload scan files"' in sql
    assert "storage.foldername(name)" in sql


def test_projects_have_single_root_version():
    sql = _all_sql()
    assert "uq_project_versions_one_root" in sql
    assert re.search(
        r"on project_versions\(project_id\)\s+where parent_version_id is null", sql
    )
    # бэкфилл корневых версий для проектов без версий
    assert "where not exists" in sql and "insert into project_versions" in sql


def test_landmarks_and_zones_belong_to_versions():
    sql = _all_sql()
    for table in ("head_landmarks", "head_zones"):
        assert re.search(
            rf"alter table {table}\s+add column if not exists version_id uuid "
            r"references project_versions\(id\) on delete cascade",
            sql,
        ), table
    assert "drop constraint if exists head_landmarks_scan_id_key" in sql
    # upsert on_conflict="version_id" требует полного UNIQUE на version_id
    assert "add constraint head_landmarks_version_id_key unique (version_id)" in sql


def test_measurements_reference_version():
    assert re.search(
        r"alter table head_measurements\s+add column if not exists version_id uuid "
        r"references project_versions\(id\)",
        _all_sql(),
    )


# ─── Q12: наследие AFO удалено ──────────────────────────────────────────────

HELMET_LINE_TYPES = {"forehead", "ear_cutout", "lower_edge"}
LEGACY_TO_HELMET = {
    "proximal": "forehead",
    "ankle": "ear_cutout",
    "distal": "lower_edge",
}


def test_trim_line_types_are_helmet_only():
    allowed = set(re.findall(r"'(\w+)'", _last_check("trim_lines_line_type_check")))
    assert allowed == set(get_args(LineType)) == HELMET_LINE_TYPES


def test_legacy_trim_lines_mapped_and_flagged_for_regeneration():
    sql = _all_sql()
    for old, new in LEGACY_TO_HELMET.items():
        assert f"when '{old}' then '{new}'" in sql, old
    assert "'needs_regeneration', true" in sql
    assert "'legacy_line_type', line_type" in sql


def test_cast_negative_scan_source_removed():
    allowed = _last_check("scans_scan_source_check")
    assert "cast_negative" not in allowed
    assert "where scan_source = 'cast_negative'" in _all_sql()


def test_afo_type_column_dropped():
    assert "alter table projects drop column if exists afo_type" in _all_sql()


# ─── P4: явные GRANT (новые проекты Supabase не выдают их по умолчанию) ─────


def _tables_in(clause: str) -> set[str]:
    return {t.strip().split(".")[-1] for t in clause.split(",") if t.strip()}


def _sql_without_comments() -> str:
    return re.sub(r"--[^\n]*", "", _all_sql())


def test_every_table_has_explicit_grants():
    sql = _sql_without_comments()
    tables = set(re.findall(r"create table (?:if not exists )?(\w+)", sql))
    to_service = set()
    grant = r"grant [^;]*?\son\s+([^;]*?)\s+to service_role"
    for clause in re.findall(grant, sql):
        to_service |= _tables_in(clause.replace("function claim_job()", ""))
    revoked_from_anon = set()
    for clause in re.findall(r"revoke all on\s+([^;]*?)\s+from anon", sql):
        revoked_from_anon |= _tables_in(clause)
    assert tables - to_service == set(), "таблицы без GRANT для service_role"
    assert tables - revoked_from_anon == set(), "таблицы без REVOKE для anon"
    assert "grant execute on function claim_job() to service_role" in sql


def test_users_cannot_update_own_profile():
    sql = _sql_without_comments()
    assert 'drop policy if exists "user_profiles_update_self"' in sql
    assert not re.search(
        r"grant [^;]*update[^;]* on user_profiles to authenticated", sql
    )


# ─── Линт миграций (P4): имена и порядок ─────────────────────────────────────


def test_migration_filenames_follow_convention():
    """AGENTS.md: supabase/migrations/YYYYMMDDHHMMSS_description.sql, без дублей."""
    names = sorted(f.name for f in MIGRATIONS.glob("*.sql"))
    bad = [n for n in names if not re.fullmatch(r"\d{14}_[a-z0-9_]+\.sql", n)]
    assert bad == []
    stamps = [n[:14] for n in names]
    assert len(stamps) == len(set(stamps)), "две миграции с одним timestamp"


def test_migrations_do_not_disable_rls_or_grant_to_anon():
    sql = _sql_without_comments()
    assert "disable row level security" not in sql
    assert not re.search(r"grant [^;]*\son\s+[^;]*\sto [^;]*\banon\b", sql)
    assert not re.search(r"using\s*\(\s*true\s*\)", sql), "политика, открытая для всех"
