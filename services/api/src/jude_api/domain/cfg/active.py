"""FN-CFG-04 Resolve active configuration value: the NOT_SET gate (TSK-CFG-04-A; FR-140,
DATA-11, SAF-02).

The single read path for configuration. Every module, and every job builder that passes
configuration to the kernel, reads values here and nowhere else:

1. The active version is read once per request (``ActiveConfigDep``: FastAPI resolves a
   dependency once per request) or once per call of ``load_active``.
2. A value that is NOT_SET, or a request made while no version is active, refuses with
   **409 CONFIG_NOT_SET**, with one gate per missing key, so the technician sees exactly what
   to configure (FN-CFG-01). Nothing is ever defaulted (DEC-029, INV-12).
3. The caller gets the value **and the configuration version**, and stores the version with
   what it produces (DATA-11), so every result can be traced to the configuration it used.

A key is a section name, or a section and field path joined by ``/`` (for example
``positive_base/extension_mm``). An unknown key is a programming error (``KeyError``), not a
user refusal.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends
import psycopg

from jude_api.domain.cfg.schema import NOT_SET, SECTIONS
from jude_api.platform.deps import Db
from jude_api.platform.errors import ApiError, Gate


@dataclass(frozen=True)
class ActiveConfig:
    version: int | None  # None: no version is active yet
    document: Mapping[str, Any] | None


@dataclass(frozen=True)
class Resolved:
    values: Mapping[str, Any]
    config_version: int

    def __getitem__(self, key: str) -> Any:
        return self.values[key]


def load_active(conn: psycopg.Connection[Any]) -> ActiveConfig:
    row = conn.execute(
        "SELECT version, document FROM governance.config_version WHERE state = 'active'"
    ).fetchone()
    return ActiveConfig(None, None) if row is None else ActiveConfig(int(row[0]), row[1])


def active_config(conn: Db) -> ActiveConfig:
    """Request dependency: the active version, read once per request."""
    return load_active(conn)


ActiveConfigDep = Annotated[ActiveConfig, Depends(active_config)]


def _lookup(document: Mapping[str, Any] | None, key: str) -> Any:
    section, *path = key.split("/")
    if section not in SECTIONS:
        raise KeyError(f"unknown configuration key {key!r}")
    if document is None:
        return NOT_SET
    value: Any = document["sections"][section]
    for part in path:
        if value == NOT_SET:
            return NOT_SET
        if not isinstance(value, Mapping) or part not in value:
            raise KeyError(f"unknown configuration key {key!r}")
        value = value[part]
    return value


def require(cfg: ActiveConfig, *keys: str) -> Resolved:
    """The values of ``keys`` from the active version, or 409 CONFIG_NOT_SET naming every
    missing key. Never a default."""
    if not keys:
        raise ValueError("require at least one key")
    values = {key: _lookup(cfg.document, key) for key in keys}
    missing = [key for key, value in values.items() if value == NOT_SET]
    if missing or cfg.version is None:
        raise ApiError(
            "CONFIG_NOT_SET",
            gates=[Gate("CONFIG_NOT_SET", detail=k) for k in (missing or list(keys))],
        )
    return Resolved(values, cfg.version)


def resolve(conn: psycopg.Connection[Any], *keys: str) -> Resolved:
    """``require`` against the active version read now (job builders, services)."""
    return require(load_active(conn), *keys)
