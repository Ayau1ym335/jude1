"""
Экспорт контракта API: docs/api/openapi.json (источник истины для TS-типов).

    cd backend && python scripts/export_openapi.py

Типы фронтенда генерируются из этого файла: `npm run api:types`.
CI проверяет, что оба файла соответствуют коду.
"""

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.main import app  # noqa: E402

OUTPUT = BACKEND.parent / "docs" / "api" / "openapi.json"


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True)
    OUTPUT.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"OpenAPI: {OUTPUT}")


if __name__ == "__main__":
    main()
