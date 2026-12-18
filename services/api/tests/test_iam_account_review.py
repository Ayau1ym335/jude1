"""UT-FN-IAM-06: the account review record (TSK-IAM-06-O; SEC-19).

The record printed by ``jude-admin account-review-record`` follows the template in
docs/runbooks/templates/FN-IAM-06-record.md and shows every reviewed account.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from jude_api.domain.iam import bootstrap
from jude_api.domain.iam.review import render_record

TEMPLATE = Path(__file__).resolve().parents[3] / "docs/runbooks/templates/FN-IAM-06-record.md"

REVIEW: dict[str, Any] = {
    "review_id": "00000000-0000-4000-8000-000000000001",
    "at_utc": datetime(2026, 12, 18, 9, 5, 30, tzinfo=UTC),
    "reviewer": "00000000-0000-4000-8000-0000000000aa",
    "reviewer_name": "Test Admin",
    "comment": "Q4 | one\nline",
    "users": [
        {"id": "u1", "display_name": "Test Admin", "login": "admin1", "role": "clinic_admin",
         "last_login_at": "2026-12-18T09:00:00+00:00"},
        {"id": "u2", "display_name": "Test Tech", "login": "tech1", "role": "technician",
         "last_login_at": None},
    ],
}  # fmt: skip


def _structure(text: str) -> list[str]:
    """Headings and table header rows: the layout, without the values."""
    cells = [[c.strip() for c in line.strip("|").split("|")] for line in text.splitlines()]
    return [line for line in text.splitlines() if line.startswith("#")] + [
        " | ".join(row) for row in cells if row[0] in ("Field", "Login")
    ]


def test_the_record_follows_the_template() -> None:
    assert _structure(render_record(REVIEW)) == _structure(TEMPLATE.read_text(encoding="utf-8"))


def test_the_record_shows_the_review_and_every_account() -> None:
    record = render_record(REVIEW)
    assert "| Recorded at | 2026-12-18 09:05 UTC |" in record
    assert "| Reviewer | Test Admin (00000000-0000-4000-8000-0000000000aa) |" in record
    assert "| Active accounts | 2 |" in record
    assert "| admin1 | Test Admin | clinic_admin | 2026-12-18T09:00:00+00:00 |  |" in record
    assert "| tech1 | Test Tech | technician | none recorded |  |" in record
    # a pipe or a line break in a value cannot break the table
    assert "| Comment | Q4 \\| one line |" in record


def test_cli_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JUDE_DATABASE_URL", raising=False)
    assert bootstrap.main(["account-review-record"]) == 2
    assert bootstrap.main(["account-review-record", "--nonsense"]) == 2
    monkeypatch.setenv("JUDE_DATABASE_URL", "postgresql://unused")
    assert bootstrap.main(["account-review-record", "--review", "not-a-uuid"]) == 2
