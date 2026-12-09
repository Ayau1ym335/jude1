"""FN-CFG-07 Production configuration safety check, API side (XC-WSK-01 stub, completed by
TSK-CFG-07-J; the pilot-readiness report is the worker's ``jude-config-check``).

- ``environment_from_env``: JUDE_ENVIRONMENT is ``production`` or ``test``, with no default.
  Only ``test`` mounts the test-only routes and registers the test-only jobs.
- ``check_no_test_only_in_production``: in production, any configuration version that carries
  ``test_only`` refuses start (step 1; CONFIG_TEST_VALUE_IN_PROD, a start-up code).
- ``record_environment``: the database records the environment it serves on first start
  (``governance.deployment``, migration 0019); a service started with another environment
  refuses start (CONFIG_TEST_VALUE_IN_PROD: a test service on a production database could
  mount test-only routes and jobs there, a production service on a test database could serve
  test values). Once production is recorded the database itself refuses test_only versions.
- An export under a test_only approval can never be released: the database refuses it
  (migration 0009).
"""

from collections.abc import Mapping
from datetime import datetime
import logging
import os
from typing import Any, Final

import psycopg

log = logging.getLogger("jude_api.config_safety")
ENVIRONMENTS: Final = ("production", "test")
TEST_VALUE_IN_PROD: Final = "CONFIG_TEST_VALUE_IN_PROD"


class ConfigSafetyError(RuntimeError):
    """The service must not start (FN-CFG-07)."""


def environment_from_env(env: Mapping[str, str] = os.environ) -> str:
    value = env.get("JUDE_ENVIRONMENT", "")
    if value not in ENVIRONMENTS:
        raise ConfigSafetyError("JUDE_ENVIRONMENT must be set to production or test (FN-CFG-07)")
    return value


def check_no_test_only_in_production(conn: psycopg.Connection[Any], environment: str) -> None:
    """Refuse start when production holds any test_only configuration version."""
    if environment != "production":
        return
    row = conn.execute("SELECT count(*) FROM governance.config_version WHERE test_only").fetchone()
    if row is not None and int(row[0]) > 0:
        log.critical("config.test_value_in_prod", extra={"error_code": TEST_VALUE_IN_PROD})
        raise ConfigSafetyError(TEST_VALUE_IN_PROD)


def record_environment(conn: psycopg.Connection[Any], environment: str, now: datetime) -> None:
    """Record the environment on first start; refuse start when it differs."""
    try:
        conn.execute(
            """INSERT INTO governance.deployment (singleton, environment, recorded_at)
               VALUES (true, %s, %s) ON CONFLICT (singleton) DO NOTHING""",
            (environment, now),
        )
        row = conn.execute("SELECT environment FROM governance.deployment").fetchone()
        conn.commit()
    except psycopg.errors.RaiseException:  # production refused: a test_only version exists
        conn.rollback()
        row = None
    if row is None or row[0] != environment:
        log.critical("config.test_value_in_prod", extra={"error_code": TEST_VALUE_IN_PROD})
        raise ConfigSafetyError(TEST_VALUE_IN_PROD)


def environment() -> str:
    """The deployment environment as a request dependency (overridden in tests)."""
    return environment_from_env()
