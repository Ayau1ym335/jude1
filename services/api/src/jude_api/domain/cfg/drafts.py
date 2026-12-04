"""FN-CFG-01 Edit configuration draft, service layer (TSK-CFG-01-B; FR-140, DATA-02, DATA-07,
FR-054, DATA-22, NFR-09; INV-12).

1. **Create** the draft as a copy of the active version, or, when no version is active, as the
   empty document with every section NOT_SET. There is one open draft; creating again returns
   it. Every key of a new installation therefore starts NOT_SET.
2. **Edit** one section at a time. The whole resulting document must satisfy config/1 and its
   cross-field rules; otherwise 422 CONFIG_SCHEMA, with one gate per JSON pointer. The draft's
   ``revision`` is its ETag: an edit needs If-Match (FN-API-01), and a stale one answers 409
   VERSION_CONFLICT.
3. **Diff:** the sections whose value differs from the active version.
4. **No audit** per edit: publication is audited (FN-CFG-02, step 4 of FN-CFG-01).

**Test-only values** (FN-CFG-07). A draft flagged ``test_only`` cannot exist in production:
creating or editing one there answers 422 TEST_ONLY_VALUE.
"""

import copy
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from jude_api.domain.cfg.schema import SECTIONS, empty_document, problems
from jude_api.platform.errors import ApiError, Gate
from jude_api.platform.iam import Requester
from jude_api.platform.idempotency import ensure_version


def active_version(conn: psycopg.Connection[Any]) -> tuple[int, dict[str, Any]] | None:
    row = conn.execute(
        "SELECT version, document FROM governance.config_version WHERE state = 'active'"
    ).fetchone()
    return None if row is None else (int(row[0]), row[1])


def _view(conn: psycopg.Connection[Any], row: tuple[Any, ...]) -> dict[str, Any]:
    draft_id, base, document, revision = row
    active = active_version(conn)
    base_doc = active[1]["sections"] if active else {}
    changed = sorted(k for k, v in document["sections"].items() if base_doc.get(k) != v)
    return {
        "id": str(draft_id),
        "base_version": base,
        "revision": revision,
        "document": document,
        "changed_sections": changed,
    }


def get_draft(conn: psycopg.Connection[Any]) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, base_version, document, revision FROM governance.config_draft"
    ).fetchone()
    return None if row is None else _view(conn, tuple(row))


def _refuse_test_only(document: dict[str, Any], environment: str) -> None:
    if environment == "production" and document.get("test_only") is True:
        raise ApiError("TEST_ONLY_VALUE", gates=[Gate("TEST_ONLY_VALUE", detail="/test_only")])


def create_draft(
    conn: psycopg.Connection[Any], who: Requester, *, test_only: bool, environment: str
) -> tuple[dict[str, Any], bool]:
    """(draft, created). The open draft is returned unchanged when one exists."""
    existing = get_draft(conn)
    if existing is not None:
        return existing, False
    active = active_version(conn)
    if active is None:
        base, document = None, empty_document(test_only=test_only)
    else:
        base, document = active[0], {**copy.deepcopy(active[1]), "test_only": test_only}
    _refuse_test_only(document, environment)
    row = conn.execute(
        """
        INSERT INTO governance.config_draft (base_version, document, revision, created_by,
                                             updated_by)
        VALUES (%s, %s, 1, %s, %s) RETURNING id, base_version, document, revision
        """,
        (base, Jsonb(document), who.user_id, who.user_id),
    ).fetchone()
    assert row is not None  # noqa: S101 - INSERT ... RETURNING
    return _view(conn, tuple(row)), True


def edit_section(
    conn: psycopg.Connection[Any],
    who: Requester,
    section: str,
    value: Any,
    *,
    expected_revision: int | None,
    environment: str,
) -> dict[str, Any]:
    """Replace one section of the open draft (If-Match on its revision)."""
    if section not in SECTIONS:
        raise ApiError("NOT_FOUND")
    row = conn.execute(
        "SELECT id, document, revision FROM governance.config_draft FOR UPDATE"
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND")
    draft_id, document, revision = row
    ensure_version(expected_revision, revision)
    _refuse_test_only(document, environment)
    candidate = copy.deepcopy(document)
    candidate["sections"][section] = value
    found = problems(candidate)
    if found:
        raise ApiError("CONFIG_SCHEMA", gates=[Gate("CONFIG_SCHEMA", detail=p) for p in found])
    updated = conn.execute(
        """
        UPDATE governance.config_draft
           SET document = %s, revision = revision + 1, updated_by = %s, updated_at = now()
         WHERE id = %s RETURNING id, base_version, document, revision
        """,
        (Jsonb(candidate), who.user_id, draft_id),
    ).fetchone()
    assert updated is not None  # noqa: S101 - the row is locked
    return _view(conn, tuple(updated))
