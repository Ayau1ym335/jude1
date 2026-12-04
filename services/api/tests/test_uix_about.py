"""UT-FN-UIX-01: the about / sign-in data of the application shell (TSK-UIX-01-B; SAF-01, NFR-08).

The intended-use statement is served exactly as approved, with its version ID, and only from
the release file; until that file exists the answer says NOT_SET. The route is public (the
sign-in screen shows it), returns the build version, and a malformed file stops the start.
"""

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from jude_api import main
from jude_api.domain.uix import about
from jude_api.main import create_app

# a synthetic placeholder for the test only: the approved text is the product owner's
SYNTHETIC = "Тестовая формулировка: не утверждённый текст.\nВторая строка «как есть»."  # noqa: RUF001 - Russian test text


def write(tmp_path: Path, **over: object) -> Path:
    doc: dict[str, object] = {
        "schema": "intended-use/1",
        "version_id": "IU-test-1",
        "text_ru": SYNTHETIC,
        "approval_ref": "test-only",
    }
    doc.update(over)
    path = tmp_path / "intended_use.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    about.intended_use.cache_clear()
    return path


def test_completion_criterion_not_set_until_the_release_carries_the_approved_text() -> None:
    about.intended_use.cache_clear()
    assert not about.STATEMENT_FILE.exists()  # the approved text has not been added yet
    r = TestClient(create_app(db_check=lambda: None, readiness_checks={})).get("/api/v1/about")
    assert r.status_code == 200  # public: no session needed
    body = r.json()
    assert body["intended_use"] == {
        "status": "NOT_SET",
        "version_id": None,
        "text_ru": None,
        "approval_ref": None,
    }
    assert body["build_version"] and body["api_contract_version"] == main.API_CONTRACT_VERSION


def test_the_approved_text_is_served_verbatim_with_its_version(tmp_path: Path) -> None:
    doc = about.about_document(write(tmp_path))
    assert doc["intended_use"] == {
        "status": "approved",
        "version_id": "IU-test-1",
        "text_ru": SYNTHETIC,
        "approval_ref": "test-only",
    }


@pytest.mark.parametrize(
    "over",
    [
        {"text_ru": ""},
        {"version_id": "has space"},
        {"schema": "intended-use/2"},
        {"colour": "blue"},
        {"approval_ref": None},
    ],
)
def test_a_malformed_statement_file_is_refused(tmp_path: Path, over: dict[str, object]) -> None:
    path = write(tmp_path, **over)
    with pytest.raises(about.StatementFileError):
        about.intended_use(path)
    about.intended_use.cache_clear()


def test_a_malformed_statement_file_stops_the_application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "intended_use.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(about, "STATEMENT_FILE", bad)
    about.intended_use.cache_clear()
    with pytest.raises(about.StatementFileError):
        create_app(db_check=lambda: None, readiness_checks={})
    about.intended_use.cache_clear()
