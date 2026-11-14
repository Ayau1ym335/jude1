"""
backend/tests/test_requirements.py

BE-02 (docs/audit/BACKEND_AUDIT.md): зависимости закреплены, инструменты
разработки отделены от runtime. Геометрические библиотеки влияют на числа
измерений, поэтому их версии фиксируются точно.
"""

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DEV_ONLY = {"pytest", "ruff", "httpx"}
# Пакеты, версию которых нельзя проверить локально (PyPI недоступен с машины
# разработчика) — допускается ограниченный диапазон.
RANGE_ALLOWED = {"fast_simplification"}


def _entries(name: str) -> list[str]:
    lines = (BACKEND / name).read_text(encoding="utf-8").splitlines()
    return [
        ln.strip()
        for ln in lines
        if ln.strip() and not ln.strip().startswith(("#", "-r"))
    ]


def _package(entry: str) -> str:
    return re.split(r"[=<>~!]", entry, maxsplit=1)[0].strip().lower()


def test_runtime_requirements_are_pinned():
    for entry in _entries("requirements.txt"):
        name = _package(entry)
        if name in RANGE_ALLOWED:
            assert re.search(r">=.+,\s*<", entry), entry
        else:
            assert re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][\w.]*", entry), (
                f"не закреплено: {entry}"
            )


def test_dev_tools_not_in_runtime():
    runtime = {_package(e) for e in _entries("requirements.txt")}
    assert not runtime & DEV_ONLY


def test_dev_requirements_include_runtime_and_tools():
    text = (BACKEND / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in text
    dev = {_package(e) for e in _entries("requirements-dev.txt")}
    assert DEV_ONLY <= dev
    for entry in _entries("requirements-dev.txt"):
        assert "==" in entry, f"не закреплено: {entry}"
