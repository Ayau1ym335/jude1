"""The web editor's copy of config/1 is the served schema (TSK-CFG-01-U).

apps/web tests the configuration draft editor (FN-CFG-01) against
packages/contracts/fixtures/config_schema.json; this keeps that file equal to
``jude_api.domain.cfg.schema.SCHEMA`` (regenerate it from SCHEMA when config/1 changes).
"""

import json
from pathlib import Path

from jude_api.domain.cfg.schema import SCHEMA

FIXTURE = Path(__file__).resolve().parents[3] / "packages/contracts/fixtures/config_schema.json"


def test_fixture_is_the_served_schema() -> None:
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == SCHEMA


def test_the_schema_has_no_default_anywhere() -> None:
    assert '"default"' not in FIXTURE.read_text(encoding="utf-8")  # INV-12, DEC-029
