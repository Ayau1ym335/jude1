"""IT-FN-CFG-04: the NOT_SET gate against Postgres (TSK-CFG-04-A).

Only the **active** version is ever read: a version waiting for second-person approval is not,
and a request made before any version is active refuses every key.
"""

from collections.abc import Callable, Iterator
from typing import Any
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from jude_api.domain.cfg.active import resolve
from jude_api.domain.cfg.schema import empty_document
from jude_api.platform.errors import ApiError

pytestmark = pytest.mark.integration

TECH = uuid.UUID("00000000-0000-4000-8000-0000000000e4")


@pytest.fixture
def url(migrated_url: str, seed_user: Callable[..., None]) -> Iterator[str]:
    seed_user(migrated_url, TECH)
    yield migrated_url
    with psycopg.connect(migrated_url) as c:
        c.execute(
            "UPDATE governance.config_version SET state = 'superseded'"
            " WHERE state IN ('active', 'pending_approval')"
        )


def add(url: str, state: str, **sections: Any) -> int:
    doc = empty_document(test_only=False)
    doc["sections"].update(sections)
    with psycopg.connect(url) as c:
        row = c.execute(
            """INSERT INTO governance.config_version (version, document, test_only, state,
                   controlled, published_by)
               SELECT coalesce(max(version), 0) + 1, %s, false, %s, false, %s
                 FROM governance.config_version RETURNING version""",
            (Jsonb(doc), state, TECH),
        ).fetchone()
    assert row is not None
    return int(row[0])


def codes(url: str, *keys: str) -> list[str | None]:
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        with pytest.raises(ApiError) as err:
            resolve(c, *keys)
    assert err.value.code == "CONFIG_NOT_SET"
    return [g.detail for g in err.value.gates]


def test_completion_criterion_unset_or_unpublished_keys_refuse_naming_them(url: str) -> None:
    assert codes(url, "time_zone") == ["time_zone"]  # nothing active yet
    v = add(url, "active", time_zone="Asia/Almaty")
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        r = resolve(c, "time_zone")
    assert (r["time_zone"], r.config_version) == ("Asia/Almaty", v)
    assert codes(url, "time_zone", "positive_base") == ["positive_base"]


def test_a_pending_version_is_never_read(url: str) -> None:
    active = add(url, "active", reimport_tolerance_mm=0.0001)
    add(url, "pending_approval", reimport_tolerance_mm=0.0002)  # awaiting FN-CFG-03
    with psycopg.connect(url) as c:
        c.execute("SET ROLE app_rw")
        r = resolve(c, "reimport_tolerance_mm")
    assert (r["reimport_tolerance_mm"], r.config_version) == (0.0001, active)
