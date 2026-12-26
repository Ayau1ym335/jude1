"""UT: the database connect timeout setting (XC-FND-08)."""

import pytest

from jude_platform.dbconn import DEFAULT_CONNECT_TIMEOUT_S, connect_timeout_s


def test_default_is_two_seconds_when_unset_or_empty() -> None:
    assert DEFAULT_CONNECT_TIMEOUT_S == 2
    assert connect_timeout_s({}) == 2
    assert connect_timeout_s({"JUDE_DB_CONNECT_TIMEOUT_S": ""}) == 2


@pytest.mark.parametrize(("raw", "seconds"), [("1", 1), ("5", 5), ("60", 60)])
def test_a_whole_number_of_seconds_is_used(raw: str, seconds: int) -> None:
    assert connect_timeout_s({"JUDE_DB_CONNECT_TIMEOUT_S": raw}) == seconds


@pytest.mark.parametrize("raw", ["0", "61", "-1", "2.5", "abc", " 3", "3 ", "٣", "1e1"])
def test_anything_else_is_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="JUDE_DB_CONNECT_TIMEOUT_S"):
        connect_timeout_s({"JUDE_DB_CONNECT_TIMEOUT_S": raw})
