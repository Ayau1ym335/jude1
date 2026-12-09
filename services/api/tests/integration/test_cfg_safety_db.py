"""IT-FN-CFG-07: production configuration safety on Postgres (TSK-CFG-07-J; FR-140, FR-014,
FR-172; TC-FR-014, TC-FR-140, TC-FR-172).

Completion criteria: the production database refuses test_only configuration; the readiness
report lists every NOT_SET key. Also: the API and the worker refuse to start on a test value
in production or on a database of the other environment.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
import io
import json
from typing import Any
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.cfg.schema import SECTIONS, empty_document
from jude_api.platform import config_safety
from jude_worker.jobs import cfg

pytestmark = pytest.mark.integration

ADMIN = uuid.UUID("00000000-0000-4000-8000-0000000000fa")
NOW = datetime(2026, 12, 9, tzinfo=UTC)


@contextmanager
def role_conn(url: str, role: str = "app_rw") -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute(f"SET ROLE {role}")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, ADMIN, role="clinic_admin")
    return empty_db_url


def publish(url: str, version: int, document: dict[str, Any], *, test_only: bool,
            state: str = "active") -> None:  # fmt: skip
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (%s, %s, %s, %s, false, %s)""",
                  (version, Jsonb(document), test_only, state, ADMIN))  # fmt: skip


def record(url: str, environment: str) -> None:
    with role_conn(url) as c:
        config_safety.record_environment(c, environment, NOW)


# --- completion criterion: the production database refuses test_only configuration -------------


def test_completion_criterion_the_production_database_refuses_test_only(url: str) -> None:
    record(url, "production")
    with pytest.raises(psycopg.errors.RaiseException, match="CONFIG_TEST_VALUE_IN_PROD"):
        publish(url, 1, empty_document(test_only=True), test_only=True)
    publish(url, 1, empty_document(test_only=False), test_only=False)  # a real version is fine
    with psycopg.connect(url) as c, pytest.raises(psycopg.errors.RaiseException):
        c.execute("UPDATE governance.config_version SET test_only = true")


def test_production_is_not_recorded_while_a_test_only_version_exists(url: str) -> None:
    publish(url, 1, empty_document(test_only=True), test_only=True)
    with pytest.raises(config_safety.ConfigSafetyError, match="CONFIG_TEST_VALUE_IN_PROD"):
        record(url, "production")
    with psycopg.connect(url) as c:
        assert c.execute("SELECT count(*) FROM governance.deployment").fetchone() == (0,)


def test_a_test_database_takes_test_only_versions(url: str) -> None:
    record(url, "test")
    publish(url, 1, empty_document(test_only=True), test_only=True)


def test_the_environment_is_recorded_once_and_a_mismatch_refuses_start(url: str) -> None:
    record(url, "test")
    record(url, "test")  # every later start of the same environment
    with pytest.raises(config_safety.ConfigSafetyError):
        record(url, "production")
    with psycopg.connect(url) as c:
        assert c.execute("SELECT environment, recorded_at FROM governance.deployment"
                         ).fetchall() == [("test", NOW)]  # fmt: skip
    with role_conn(url) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE governance.deployment SET environment = 'production'")


# --- completion criterion: the report lists every NOT_SET key ----------------------------------


def test_completion_criterion_the_report_lists_every_not_set_key(url: str) -> None:
    document = empty_document(test_only=False)
    document["sections"]["time_zone"] = "Asia/Almaty"
    publish(url, 1, document, test_only=False)
    with role_conn(url, "worker_rw") as c:  # the worker reads with its own role
        report = cfg.check(c, "production")
    assert report["not_set_keys"] == sorted(s for s in SECTIONS if s != "time_zone")
    assert (report["config_version"], report["ready"], report["test_only"]) == (1, False, False)


def test_no_active_version_is_not_ready(url: str) -> None:
    with role_conn(url, "worker_rw") as c:
        report = cfg.check(c, "test")
    assert (report["no_active_version"], report["ready"]) == (True, False)


# --- start-up refusals and the command ----------------------------------------------------------


def test_the_worker_check_refuses_a_test_value_in_production(url: str) -> None:
    publish(url, 1, empty_document(test_only=True), test_only=True, state="superseded")
    with role_conn(url, "worker_rw") as c:
        with pytest.raises(cfg.TestValueInProductionError):
            cfg.check(c, "production")
        assert cfg.check(c, "test")["test_only"] is True  # a test environment runs


def test_the_command_prints_the_report_and_exits_by_outcome(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    env = {"JUDE_DATABASE_URL": url, "JUDE_ENVIRONMENT": "production"}
    assert cfg.main([], env) == 0
    assert cfg.main(["--require-ready"], env) == cfg.EXIT_NOT_READY
    lines = out.getvalue().splitlines()
    assert json.loads(lines[0])["no_active_version"] is True and len(lines) == 2
    document = {**empty_document(test_only=False), "sections": {}}
    publish(url, 1, document, test_only=False)
    assert cfg.main(["--require-ready"], env) == 0
    assert json.loads(out.getvalue().splitlines()[-1])["ready"] is True
    publish(url, 2, empty_document(test_only=True), test_only=True, state="superseded")
    assert cfg.main([], env) == cfg.EXIT_TEST_VALUE
    assert cfg.main([], {**env, "JUDE_ENVIRONMENT": "test"}) == 0
    with pytest.raises(RuntimeError, match="JUDE_ENVIRONMENT"):
        cfg.main([], {"JUDE_DATABASE_URL": url})


def test_the_worker_does_not_start_on_a_test_value_in_production(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jude_worker.main import refuse_test_values_in_production

    monkeypatch.setenv("JUDE_DATABASE_URL", url)
    refuse_test_values_in_production("production")  # nothing test_only: starts
    publish(url, 1, empty_document(test_only=True), test_only=True)
    with pytest.raises(SystemExit) as stopped:
        refuse_test_values_in_production("production")
    assert stopped.value.code == cfg.EXIT_TEST_VALUE
    refuse_test_values_in_production("test")
