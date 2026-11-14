"""
backend/tests/test_structure.py

BE-04 (docs/audit/BACKEND_AUDIT.md): у каждого символа один путь импорта.
Пакеты-«прокладки» с реэкспортом удалены и не должны вернуться.
"""

import importlib.util
import re
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "module",
    ["app.routers", "app.geometry", "app.dependencies", "app.services.database"],
)
def test_compatibility_shims_removed(module):
    assert importlib.util.find_spec(module) is None, f"{module} снова появился"


def test_routers_do_not_touch_database_or_storage():
    """BE-03: запросы к БД и Storage — в services/, роутеры только связывают HTTP."""
    api_dir = Path(__file__).resolve().parents[1] / "app" / "api"
    offenders = [
        f"{path.name}:{number}"
        for path in sorted(api_dir.glob("*.py"))
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
        if re.search(r"\.table\(|\.storage\b|\.rpc\(|get_supabase\(", line)
    ]
    assert offenders == []
