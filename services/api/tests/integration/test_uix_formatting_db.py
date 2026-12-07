"""IT-FN-UIX-06: display settings from the active configuration, on Postgres (TSK-UIX-06-B;
NFR-09, NFR-08).

Completion criterion: display decimals follow the configuration; the database stores full
precision (formatting is display only and writes nothing).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from jude_api.domain.uix.formatting import format_number
from jude_api.main import create_app
from jude_api.platform import config_safety, deps

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000f6")
DRAFT = "/api/v1/config/draft"
SETTINGS = "/api/v1/display-settings"
FINE = 0.000123456789  # a stored value with more places than any display setting


@contextmanager
def app_conn(url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        c.commit()
        yield c


@pytest.fixture
def url(empty_db_url: str, seed_user: Callable[..., None]) -> str:
    from jude_api.db.migrate import upgrade

    upgrade(empty_db_url)
    seed_user(empty_db_url, TECH)
    return empty_db_url


def client(url: str, role: str = "technician") -> TestClient:
    app = create_app(db_check=lambda: None, readiness_checks={})

    def db() -> Iterator[psycopg.Connection[Any]]:
        with app_conn(url) as c:
            yield c

    app.dependency_overrides[deps.db] = db
    app.dependency_overrides[deps.requester] = lambda: deps.Requester(
        user_id=TECH, role=role, session_id="0" * 64, ui_session_id=None
    )
    app.dependency_overrides[config_safety.environment] = lambda: "test"
    return TestClient(app, raise_server_exceptions=False)


def key(**extra: str) -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4()), **extra}


def publish(api: TestClient, sections: dict[str, Any]) -> int:
    assert api.post(DRAFT, json={"test_only": False}, headers=key()).status_code in (200, 201)
    for name, value in sections.items():
        rev = api.get(DRAFT).json()["revision"]
        r = api.put(f"{DRAFT}/sections/{name}", json={"value": value},
                    headers=key(**{"If-Match": f'"{rev}"'}))  # fmt: skip
        assert r.status_code == 200, r.text
    rev = api.get(DRAFT).json()["revision"]
    r = api.post(f"{DRAFT}/publish", json={}, headers=key(**{"If-Match": f'"{rev}"'}))
    assert r.status_code == 201, r.text
    return int(r.json()["version"])


def stored(url: str, version: int) -> Any:
    with psycopg.connect(url) as c:
        row = c.execute(
            "SELECT (document #>> '{sections,reimport_tolerance_mm}')::float8"
            " FROM governance.config_version WHERE version = %s",
            (version,),
        ).fetchone()
    assert row is not None
    return row[0]


def test_without_an_active_version_the_settings_are_not_set(url: str) -> None:
    r = client(url).get(SETTINGS)
    assert (r.status_code, r.json()["error"]) == (409, "CONFIG_NOT_SET")
    assert [g["detail"] for g in r.json()["gates"]] == ["display_decimals", "time_zone"]


def test_completion_criterion_decimals_follow_config_and_storage_keeps_full_precision(
    url: str,
) -> None:
    api = client(url)
    first = publish(api, {"display_decimals": {"length_mm": 2, "angle_deg": 1, "percent": 1},
                          "time_zone": "Asia/Almaty", "reimport_tolerance_mm": FINE})  # fmt: skip
    body = api.get(SETTINGS).json()
    assert body == {
        "config_version": first,
        "display_decimals": {"length_mm": 2, "angle_deg": 1, "percent": 1},
        "time_zone": "Asia/Almaty",
    }
    value = stored(url, first)
    assert format_number(value, body["display_decimals"]["length_mm"]) == "0.00"
    assert value == FINE and value.hex() == FINE.hex()  # full precision in the database

    second = publish(api, {"display_decimals": {"length_mm": 6, "angle_deg": 1, "percent": 1}})
    body = client(url, "clinic_admin").get(SETTINGS).json()
    assert (body["config_version"], body["display_decimals"]["length_mm"]) == (second, 6)
    assert format_number(stored(url, second), 6) == "0.000123"
    assert stored(url, second).hex() == FINE.hex()  # a display change touches no stored value
