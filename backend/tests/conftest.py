"""
Общие фикстуры тестов backend.
"""

from unittest.mock import patch

import pytest

from tests.fake_supabase import FakeDb


@pytest.fixture(autouse=True)
def audit_log_in_memory():
    """
    Журнал аудита (app.services.audit) пишет service-role клиентом. В тестах —
    in-memory, чтобы чтение данных не уходило в реальный Supabase.
    Тесты журнала подменяют его своим патчем поверх этого.
    """
    service = FakeDb({"audit_events": []})
    with patch("app.services.audit.get_supabase", return_value=service):
        yield service
