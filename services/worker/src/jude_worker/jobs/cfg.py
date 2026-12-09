"""FN-CFG-07 Production configuration safety check (TSK-CFG-07-J; FR-140, FR-014, FR-172).

A job-scoped worker process, run at worker start-up and before the pilot:

    jude-config-check [--require-ready]     prints the readiness report (JSON) on stdout

1. **Test values in production.** In production (JUDE_ENVIRONMENT, no default), any
   configuration version carrying ``test_only`` refuses: ``check`` raises
   ``TestValueInProductionError``, the command exits 1 and the worker does not start (it logs
   CONFIG_TEST_VALUE_IN_PROD). The database refuses such a version too (migration 0019), and the
   API refuses to start (``jude_api.platform.config_safety``).
2. **Pilot readiness.** The report lists every key of the active configuration that is still
   NOT_SET (sections, fields, list items, as ``section/field/...`` paths, sorted: the stored
   document is jsonb, which does not keep key order),
   so the clinic sees what must be configured before real use (DEC-029: nothing is
   defaulted). ``ready`` is true only with an active version, no NOT_SET key and no test_only
   value in production. With ``--require-ready`` a report that is not ready exits 2, for a
   pre-pilot gate; a plain run exits 0.

The report is ``{environment, config_version, test_only, no_active_version, not_set_keys,
ready}``. It holds key names only, never values.
"""

import argparse
from collections.abc import Iterator, Mapping, Sequence
import json
import logging
import os
import sys
from typing import Any, Final

import psycopg

NOT_SET: Final = "NOT_SET"
TEST_VALUE_IN_PROD: Final = "CONFIG_TEST_VALUE_IN_PROD"
EXIT_TEST_VALUE: Final = 1
EXIT_NOT_READY: Final = 2

log = logging.getLogger("jude_worker.cfg")


class TestValueInProductionError(RuntimeError):
    """Production holds a test_only configuration version (FN-CFG-07 step 1)."""

    __test__ = False  # not a pytest class

    def __init__(self) -> None:
        super().__init__(TEST_VALUE_IN_PROD)


def not_set_keys(document: Mapping[str, Any] | None) -> list[str]:
    """Every NOT_SET value of a config/1 document, as sorted key paths."""

    def walk(value: Any, path: str) -> Iterator[str]:
        if value == NOT_SET:
            yield path
        elif isinstance(value, Mapping):
            for key, item in value.items():
                yield from walk(item, f"{path}/{key}")
        elif isinstance(value, list):
            for i, item in enumerate(value):
                yield from walk(item, f"{path}/{i}")

    sections = (document or {}).get("sections", {})
    return sorted(key for name, value in sections.items() for key in walk(value, name))


def readiness_report(
    environment: str, version: int | None, document: Mapping[str, Any] | None,
    any_test_only: bool,
) -> dict[str, Any]:  # fmt: skip
    keys = not_set_keys(document)
    test_only = bool(document and document.get("test_only")) or any_test_only
    refused = environment == "production" and test_only
    return {
        "environment": environment,
        "config_version": version,
        "test_only": test_only,
        "no_active_version": version is None,
        "not_set_keys": keys,
        "ready": version is not None and not keys and not refused,
    }


def check(conn: psycopg.Connection[Any], environment: str) -> dict[str, Any]:
    """The readiness report; raises in production when any version is test_only."""
    row = conn.execute(
        """SELECT (SELECT bool_or(test_only) FROM governance.config_version),
                  (SELECT version FROM governance.config_version WHERE state = 'active'),
                  (SELECT document FROM governance.config_version WHERE state = 'active')"""
    ).fetchone()
    assert row is not None  # noqa: S101 - a SELECT without FROM returns one row
    any_test_only, version, document = bool(row[0]), row[1], row[2]
    if environment == "production" and any_test_only:
        log.critical("config.test_value_in_prod", extra={"error_code": TEST_VALUE_IN_PROD})
        raise TestValueInProductionError
    return readiness_report(environment, version, document, any_test_only)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] = os.environ) -> int:
    from jude_worker.main import environment_from_env

    parser = argparse.ArgumentParser(prog="jude-config-check", description=__doc__.split("\n")[0])
    parser.add_argument("--require-ready", action="store_true",
                        help="exit 2 unless the configuration is ready for the pilot")  # fmt: skip
    args = parser.parse_args(argv)
    environment = environment_from_env(env)
    with psycopg.connect(env["JUDE_DATABASE_URL"]) as conn:
        try:
            report = check(conn, environment)
        except TestValueInProductionError:
            return EXIT_TEST_VALUE
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")
    return EXIT_NOT_READY if args.require_ready and not report["ready"] else 0


def cli() -> None:  # pragma: no cover - console entry point
    raise SystemExit(main())
