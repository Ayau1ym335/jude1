"""
backend/tests/test_openapi_contract.py

docs/api/openapi.json — контракт API и источник TS-типов фронтенда (FE-02).
Файл должен соответствовать коду: python scripts/export_openapi.py
"""

import json
from pathlib import Path

from app.main import app

CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"


def test_contract_file_matches_code():
    stored = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert stored == json.loads(json.dumps(app.openapi())), (
        "Контракт устарел: выполните python scripts/export_openapi.py "
        "и npm run api:types"
    )
