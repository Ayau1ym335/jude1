"""
clinic_id на всех таблицах с данными пациентов (DB-11, решение Q1).

Значение ставит триггер из родительской строки: клиент не может его подменить,
а политики RLS сравнивают одну колонку вместо цепочки JOIN.
"""

import psycopg
import pytest

from tests.integration.conftest import as_user

CHILD_TABLES = (
    "scans",
    "projects",
    "project_versions",
    "trim_lines",
    "head_measurements",
    "head_landmarks",
    "head_zones",
)


@pytest.mark.parametrize("table", CHILD_TABLES)
def test_trigger_fills_clinic_id_from_parent(pg, tenants, table):
    a, b = tenants
    for tenant in (a, b):
        row = pg.execute(
            f"select clinic_id from public.{table} where id = %s",
            (tenant.row_id(table),),
        ).fetchone()
        assert row == (tenant.clinic,)


@pytest.mark.parametrize("table", CHILD_TABLES + ("patients",))
def test_clinic_id_required_for_new_rows(pg, tenants, table):
    constraint = pg.execute(
        "select pg_get_constraintdef(oid) from pg_constraint "
        "where conrelid = %s::regclass and conname = %s",
        (f"public.{table}", f"{table}_clinic_id_required"),
    ).fetchone()
    assert constraint and "clinic_id IS NOT NULL" in constraint[0]


def test_new_patient_requires_clinic(pg, tenants):
    pg.execute("savepoint c")
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.execute(
            "insert into patients (anonymized_identifier) values ('SYN-NOCLINIC')"
        )
    pg.execute("rollback to savepoint c")


def test_client_cannot_spoof_clinic_id_on_insert(pg, tenants):
    a, b = tenants
    with as_user(pg, a.technician):
        scan = pg.execute(
            "insert into scans (patient_id, file_url, clinic_id) "
            "values (%s, 'k.stl', %s) returning clinic_id",
            (a.patient, b.clinic),
        ).fetchone()
    assert scan == (a.clinic,)


def test_client_cannot_move_row_to_other_clinic(pg, tenants):
    a, b = tenants
    with as_user(pg, a.technician):
        pg.execute(
            "update projects set clinic_id = %s where id = %s", (b.clinic, a.project)
        )
    row = pg.execute("select clinic_id from projects where id = %s", (a.project,))
    assert row.fetchone() == (a.clinic,)


def test_patient_cannot_change_clinic(pg, tenants):
    """Иначе дочерние строки разойдутся с клиникой пациента."""
    a, b = tenants
    pg.execute("savepoint c")
    with pytest.raises(psycopg.errors.RaiseException):
        pg.execute(
            "update patients set clinic_id = %s where id = %s", (b.clinic, a.patient)
        )
    pg.execute("rollback to savepoint c")


@pytest.mark.parametrize("table", CHILD_TABLES)
def test_policies_use_clinic_column_without_joins(pg, tenants, table):
    rows = pg.execute(
        "select policyname, coalesce(qual, '') || coalesce(with_check, '') "
        "from pg_policies where schemaname = 'public' and tablename = %s",
        (table,),
    ).fetchall()
    assert rows, table
    for name, expr in rows:
        assert "clinic_id" in expr, name
        assert "JOIN" not in expr.upper(), name


def test_clinic_id_is_indexed(pg, tenants):
    indexed = {
        r[0]
        for r in pg.execute(
            "select tablename from pg_indexes where schemaname = 'public' "
            "and indexdef like '%%(clinic_id%%'"
        )
    }
    assert set(CHILD_TABLES) <= indexed
