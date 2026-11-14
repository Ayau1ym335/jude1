"""
RLS и права на настоящем Postgres (TEST-02): клиника — арендатор (Q1).

В отличие от tests/test_rls.py (поиск по тексту миграций), здесь политики и
GRANT исполняются: запросы идут от роли authenticated/anon с JWT-claims,
как у PostgREST.
"""

import uuid

import psycopg
import pytest

from tests.integration.conftest import as_user, rejected, unchanged, visible

PATIENT_TABLES = (
    "clinics",
    "patients",
    "scans",
    "projects",
    "project_versions",
    "trim_lines",
    "head_measurements",
    "head_landmarks",
    "head_zones",
)


@pytest.mark.parametrize("table", PATIENT_TABLES)
def test_technician_sees_only_own_clinic(pg, tenants, table):
    a, b = tenants
    ids = [a.row_id(table), b.row_id(table)]
    with as_user(pg, a.technician):
        assert visible(pg, table, ids) == {a.row_id(table)}
    with as_user(pg, b.technician):
        assert visible(pg, table, ids) == {b.row_id(table)}


@pytest.mark.parametrize(
    "table", PATIENT_TABLES + ("user_profiles", "audit_events", "jobs")
)
def test_anon_has_no_access(pg, tenants, table):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_user(pg, None):
            pg.execute(f"select 1 from public.{table} limit 1")


def test_user_without_profile_sees_nothing(pg, tenants):
    stranger = uuid.uuid4()
    pg.execute(
        "insert into auth.users (id, instance_id, aud, role, email) values "
        "(%s, '00000000-0000-0000-0000-000000000000', 'authenticated', "
        "'authenticated', 'x@example.test')",
        (stranger,),
    )
    with as_user(pg, stranger):
        for table in PATIENT_TABLES:
            assert pg.execute(f"select count(*) from public.{table}").fetchone()[0] == 0


# ─── Запись в чужую клинику ──────────────────────────────────────────────────

CROSS_CLINIC_INSERTS = {
    "patient": (
        "insert into patients (clinic_id, anonymized_identifier) values (%s, 'SYN-X')",
        lambda a: (a.clinic,),
    ),
    "scan": (
        "insert into scans (patient_id, file_url) values (%s, 'clinics/x/y.stl')",
        lambda a: (a.patient,),
    ),
    "project": (
        "insert into projects (patient_id, scan_id) values (%s, %s)",
        lambda a: (a.patient, a.scan),
    ),
    "version": (
        "insert into project_versions (project_id, parent_version_id, mesh_url) "
        "values (%s, %s, 'm.stl')",
        lambda a: (a.project, a.version),
    ),
    "trim_line": (
        "insert into trim_lines (version_id, line_type, geometry_data) "
        "values (%s, 'lower_edge', '{}')",
        lambda a: (a.version,),
    ),
    "measurement": (
        "insert into head_measurements (scan_id, patient_id) values (%s, %s)",
        lambda a: (a.scan, a.patient),
    ),
}


@pytest.mark.parametrize("kind", CROSS_CLINIC_INSERTS)
def test_cannot_write_into_other_clinic(pg, tenants, kind):
    a, b = tenants
    sql, params = CROSS_CLINIC_INSERTS[kind]
    assert rejected(pg, b.technician, sql, params(a))


@pytest.mark.parametrize("kind", CROSS_CLINIC_INSERTS)
def test_can_write_into_own_clinic(pg, tenants, kind):
    """Контроль к тесту выше: та же вставка в свою клинику проходит."""
    a, _ = tenants
    sql, params = CROSS_CLINIC_INSERTS[kind]
    if kind == "patient":
        params = lambda t: (t.clinic,)  # noqa: E731
    assert not rejected(pg, a.technician, sql, params(a))


@pytest.mark.parametrize(
    "sql",
    [
        "update patients set notes = 'x' where id = %s",
        "update projects set status = 'exported' where patient_id = %s",
        "update head_landmarks set source = 'auto' where scan_id in "
        "(select id from scans where patient_id = %s)",
        "delete from head_zones where project_id in "
        "(select id from projects where patient_id = %s)",
    ],
)
def test_cannot_change_other_clinic_rows(pg, tenants, sql):
    a, b = tenants
    assert unchanged(pg, b.technician, sql, (a.patient,))
    with as_user(pg, a.technician):
        assert pg.execute(sql, (a.patient,)).rowcount == 1


@pytest.mark.parametrize(
    "sql",
    [
        "delete from patients where id = %s",
        "delete from scans where patient_id = %s",
        "update scans set validation_status = 'valid' where patient_id = %s",
        "delete from head_measurements where patient_id = %s",
    ],
)
def test_users_cannot_delete_or_revalidate(pg, tenants, sql):
    """Удаление — серверный путь «стереть» (Q10); статус скана ставит worker."""
    a, _ = tenants
    assert unchanged(pg, a.technician, sql, (a.patient,))


# ─── Роли: technician / clinic_admin ─────────────────────────────────────────


def test_only_clinic_admin_updates_own_clinic_settings(pg, tenants):
    a, b = tenants
    sql = 'update clinics set settings = \'{"protocol": {"version": 1}}\' where id = %s'
    assert unchanged(pg, a.technician, sql, (a.clinic,))
    with as_user(pg, a.admin):
        assert pg.execute(sql, (a.clinic,)).rowcount == 1
        assert pg.execute(sql, (b.clinic,)).rowcount == 0
    assert unchanged(
        pg, a.admin, "update clinics set name = 'x' where id = %s", (a.clinic,)
    )


@pytest.mark.parametrize(
    "change",
    [
        "role = 'clinic_admin'",
        "clinic_id = (select id from clinics where name = 'Clinic B (synthetic)')",
    ],
)
def test_user_cannot_escalate_own_profile(pg, tenants, change):
    """Технолог не может назначить себя админом или перейти в другую клинику."""
    a, _ = tenants
    sql = f"update user_profiles set {change} where user_id = %s"
    assert unchanged(pg, a.technician, sql, (a.technician,))
    row = pg.execute(
        "select role, clinic_id from user_profiles where user_id = %s", (a.technician,)
    ).fetchone()
    assert row == ("technician", a.clinic)


def test_user_reads_only_own_profile(pg, tenants):
    a, b = tenants
    with as_user(pg, a.technician):
        rows = pg.execute("select user_id from user_profiles").fetchall()
    assert rows == [(a.technician,)]


def test_role_values_limited(pg, tenants):
    a, _ = tenants
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.execute(
            "update user_profiles set role = 'admin' where user_id = %s",
            (a.technician,),
        )


# ─── Журнал аудита и очередь задач ───────────────────────────────────────────


def test_audit_log_readable_only_by_own_clinic_admin(pg, tenants):
    a, b = tenants
    ids = [a.audit_event, b.audit_event]
    with as_user(pg, a.technician):
        assert visible(pg, "audit_events", ids) == set()
    with as_user(pg, a.admin):
        assert visible(pg, "audit_events", ids) == {a.audit_event}


def test_audit_log_is_append_only_for_users(pg, tenants):
    a, _ = tenants
    assert unchanged(pg, a.admin, "delete from audit_events")
    assert unchanged(pg, a.admin, "update audit_events set meta = '{}'")
    assert rejected(
        pg,
        a.admin,
        "insert into audit_events (user_id, clinic_id, action, entity) "
        "values (%s, %s, 'read', 'patient')",
        (a.admin, a.clinic),
    )


def test_jobs_queue_closed_to_users(pg, tenants):
    a, _ = tenants
    pg.execute("insert into jobs (kind) values ('validate_scan')")
    assert rejected(pg, a.admin, "select count(*) from jobs")
    assert rejected(pg, a.admin, "select * from claim_job()")


def test_service_role_can_run_worker_and_audit(pg, tenants):
    """service_role обходит RLS, но не GRANT: проверяем права worker и журнала."""
    a, _ = tenants
    job = pg.execute(
        "insert into jobs (kind) values ('validate_scan') returning id"
    ).fetchone()[0]
    pg.execute("savepoint svc")
    pg.execute("set local role service_role")
    claimed = pg.execute("select id from claim_job()").fetchall()
    pg.execute(
        "update scans set validation_status = 'invalid' where id = %s", (a.scan,)
    )
    pg.execute(
        "insert into audit_events (user_id, clinic_id, action, entity) "
        "values (%s, %s, 'download', 'scan')",
        (a.technician, a.clinic),
    )
    assert pg.execute("select count(*) from patients").fetchone()[0] >= 2
    pg.execute("reset role")
    pg.execute("release savepoint svc")
    assert claimed == [(job,)]
    assert rejected(pg, None, "select 1 from jobs")  # anon — нет


# ─── Storage: файлы сканов по папке клиники (SEC-03) ─────────────────────────


def test_scan_files_scoped_to_clinic_folder(pg, tenants):
    a, b = tenants
    own = f"clinics/{a.clinic}/patients/{a.patient}/visit2.stl"
    other = f"clinics/{b.clinic}/patients/{b.patient}/visit2.stl"
    insert = "insert into storage.objects (bucket_id, name) values ('scan-files', %s)"
    with as_user(pg, a.technician):
        names = {
            r[0]
            for r in pg.execute(
                "select name from storage.objects where bucket_id = 'scan-files'"
            )
        }
    assert names == {f"clinics/{a.clinic}/patients/{a.patient}/head.stl"}
    assert not rejected(pg, a.technician, insert, (own,))
    assert rejected(pg, a.technician, insert, (other,))


# ─── Ограничения схемы (решения P0–P3 на настоящей базе) ─────────────────────


@pytest.mark.parametrize(
    "sql, error",
    [
        (
            "insert into trim_lines (version_id, line_type, geometry_data) "
            "values (%(version)s, 'proximal', '{}')",
            psycopg.errors.CheckViolation,
        ),
        (
            "update scans set scan_source = 'cast_negative' where id = %(scan)s",
            psycopg.errors.CheckViolation,
        ),
        (
            "insert into project_versions (project_id, mesh_url) "
            "values (%(project)s, 'second-root.stl')",
            psycopg.errors.UniqueViolation,
        ),
        (
            "insert into head_landmarks (scan_id, version_id) "
            "values (%(scan)s, %(version)s)",
            psycopg.errors.UniqueViolation,
        ),
        ("select afo_type from projects", psycopg.errors.UndefinedColumn),
    ],
)
def test_schema_constraints(pg, tenants, sql, error):
    a, _ = tenants
    params = {"version": a.version, "scan": a.scan, "project": a.project}
    pg.execute("savepoint c")
    with pytest.raises(error):
        pg.execute(sql, params)
    pg.execute("rollback to savepoint c")


def test_algorithm_author_type_and_migrated_line_flag_allowed(pg, tenants):
    a, _ = tenants
    pg.execute(
        "insert into project_versions (project_id, parent_version_id, mesh_url, "
        "author_type) values (%s, %s, 'mm.stl', 'algorithm')",
        (a.project, a.version),
    )
    pg.execute(
        "insert into trim_lines (version_id, line_type, geometry_data) values "
        "(%s, 'ear_cutout', '{\"needs_regeneration\": true}')",
        (a.version,),
    )


def test_preview_key_passes_real_storage_policies(pg, tenants):
    """Ключ превью, который строит worker, разрешён своей клинике и закрыт чужой."""
    from app.services.scan_validation import preview_storage_key

    a, b = tenants
    source = f"clinics/{a.clinic}/patients/{a.patient}/head.stl"
    key = preview_storage_key(source, str(a.scan))
    insert = "insert into storage.objects (bucket_id, name) values ('scan-files', %s)"
    assert rejected(pg, b.technician, insert, (key,))
    assert not rejected(pg, a.technician, insert, (key,))
    select = (
        "select 1 from storage.objects where bucket_id = 'scan-files' and name = %s"
    )
    pg.execute(
        "insert into storage.objects (bucket_id, name) values ('scan-files', %s)",
        (key + ".b",),
    )
    with as_user(pg, a.technician):
        assert pg.execute(select, (key + ".b",)).fetchone() == (1,)
    with as_user(pg, b.technician):
        assert pg.execute(select, (key + ".b",)).fetchone() is None
