"""FN-CFG-07 Production configuration safety check: the stub needed by the walking skeleton
(XC-WSK-01, IDR-31). The full check, including the pilot-readiness report of NOT_SET keys, is
TSK-CFG-07.

- ``environment_from_env``: JUDE_ENVIRONMENT is ``production`` or ``test``, with no default.
  Only ``test`` mounts the test-only routes and registers the test-only jobs.
- ``check_no_test_only_in_production``: in production, any configuration version that carries
  ``test_only`` refuses start (step 1; CONFIG_TEST_VALUE_IN_PROD, a start-up code).
- An export under a test_only approval can never be released: the database refuses it
  (migration 0009).
"""

from collections.abc import Mapping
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


def environment() -> str:
    """The deployment environment as a request dependency (overridden in tests)."""
    return environment_from_env()
