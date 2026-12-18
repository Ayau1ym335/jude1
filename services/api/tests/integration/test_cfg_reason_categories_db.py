"""IT-TSK-SCN-10-U: the clinic's reason categories for the reason-recording screens, on Postgres
(DATA-22). Resolved from the active configuration (FN-CFG-04): never a default list, 409
CONFIG_NOT_SET while unset; technicians and clinic admins read it. Test-only configuration.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.cfg.schema import empty_document
from jude_api.main import create_app
from jude_api.platform import config_safety, deps

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000f7")
URL_PATH = "/api/v1/reason-categories"
CATEGORIES = [{"code": "scan_ok_visually", "name_ru": "Скан проверен визуально"},
              {"code": "rescan_impossible", "name_ru": "Повторный скан невозможен"}]  # fmt: skip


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


def activate(url: str, categories: Any) -> None:
    doc = empty_document(test_only=True)
    doc["sections"]["reason_categories"] = categories
    with psycopg.connect(url) as c:
        c.execute("""INSERT INTO governance.config_version (version, document, test_only, state,
                         controlled, published_by) VALUES (4, %s, true, 'active', false, %s)""",
                  (Jsonb(doc), TECH))  # fmt: skip


def test_without_a_configuration_or_while_unset_there_is_no_list(url: str) -> None:
    r = client(url).get(URL_PATH)
    assert r.status_code == 409 and r.json()["error"] == "CONFIG_NOT_SET"
    activate(url, "NOT_SET")
    r = client(url).get(URL_PATH)
    assert r.status_code == 409 and r.json()["gates"][0]["detail"] == "reason_categories"


def test_the_configured_list_in_its_order_for_both_roles(url: str) -> None:
    activate(url, CATEGORIES)
    for role in ("technician", "clinic_admin"):
        r = client(url, role).get(URL_PATH)
        assert r.status_code == 200, r.text
        assert r.json() == {"config_version": 4, "categories": CATEGORIES}
