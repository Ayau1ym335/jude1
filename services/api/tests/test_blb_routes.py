"""UT-FN-BLB-02: blob retrieval wiring (TSK-BLB-02-A). The DB paths are in IT-FN-BLB-02."""

import importlib.util
from pathlib import Path

from jude_api.main import create_app
from jude_api.platform.aud_read import READ_EVENTS
from jude_api.platform.blb_routes import BLOBS_PREFIX, NOT_SERVED, READ_KIND
from jude_api.platform.errors import catalogue

VERSIONS = Path(__file__).resolve().parents[1] / "src" / "jude_api" / "migrations" / "versions"


def _artifact_kinds() -> tuple[str, ...]:
    spec = importlib.util.spec_from_file_location("baseline", VERSIONS / "0001_baseline.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(module.ARTIFACT_KINDS)


def test_every_artifact_kind_is_served_with_a_read_event_or_excluded() -> None:
    kinds = set(_artifact_kinds())
    assert set(READ_KIND) | NOT_SERVED == kinds and not set(READ_KIND) & NOT_SERVED
    assert all(READ_EVENTS[k].event_type == "blob.read" or k.value in ("export", "report")
               for k in READ_KIND.values())  # fmt: skip


def test_route_is_registered_under_the_case_read_action() -> None:
    app = create_app(db_check=lambda: None, readiness_checks={})
    paths = app.openapi()["paths"]
    assert f"{BLOBS_PREFIX}/{{sha}}" in paths
    op = paths[f"{BLOBS_PREFIX}/{{sha}}"]["get"]
    assert "application/octet-stream" in op["responses"]["200"]["content"]


def test_integrity_hold_code_is_a_catalogued_409() -> None:
    entry = catalogue()["CASE_INTEGRITY_HOLD"]
    assert (entry["kind"], entry["http_status"]) == ("refusal", 409)
    assert catalogue()["BLOB_MISSING"]["http_status"] == 500
