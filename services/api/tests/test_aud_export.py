"""UT-FN-AUD-05: the audit CSV format (TSK-AUD-05-B; INT-07).

Completion criteria (format part): the CSV parses and Cyrillic is preserved. Row count = view
count runs on Postgres: tests/integration/test_aud_export_db.py.
"""

import csv
from datetime import UTC, datetime
import io
import json
import uuid

from jude_api.domain.aud.export import HEADER, filter_label, render_csv
from jude_api.domain.aud.log_view import AuditFilter
from jude_api.platform.authz import matrix

AT = datetime(2026, 12, 9, 8, 30, 15, 123456, tzinfo=UTC)


def row(seq: int, **kw: object) -> dict[str, object]:
    return {"seq": seq, "at_utc": AT, "type": "case.created", "user_id": None, "role": None,
            "object_type": "case", "object_id": "J-0000000A", "object_version": None,
            "summary_before": None, "summary_after": None, "hash": "a" * 64, **kw}  # fmt: skip


def parse(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_completion_criterion_csv_parses_and_cyrillic_is_preserved() -> None:
    who = str(uuid.UUID(int=5))
    data = render_csv([
        row(2, user_id=who, role="clinic_admin", object_id='J-0, "quoted"',
            summary_after={"reason": "Пациент перевёл файл", "n": 1}),
        row(1),
    ])  # fmt: skip
    assert data.startswith("﻿".encode())  # BOM: spreadsheets show Cyrillic
    assert b"\r\n" in data and data.endswith(b"\r\n")  # RFC 4180 line ends
    table = parse(data)
    assert table[0] == list(HEADER)
    first = dict(zip(HEADER, table[1], strict=True))
    assert first["object_id"] == 'J-0, "quoted"'  # quoting round-trips
    assert first["at_utc"] == "2026-12-09T08:30:15.123456Z"
    summary = json.loads(first["summary"])
    assert summary == {"after": {"n": 1, "reason": "Пациент перевёл файл"}, "before": None}
    assert "Пациент" in data.decode("utf-8-sig")  # not \\u-escaped
    assert [r[0] for r in table[1:]] == ["2", "1"]
    assert dict(zip(HEADER, table[2], strict=True))["user_id"] == ""


def test_an_empty_log_is_a_header() -> None:
    assert parse(render_csv([])) == [list(HEADER)]


def test_the_filter_label_names_only_the_filter() -> None:
    flt = AuditFilter(case_id="J-0000000A", type="case.created", at_from=AT)
    expected = {"at_from": "2026-12-09T08:30:15.123456Z", "case_id": "J-0000000A",
                "type": "case.created"}  # fmt: skip
    assert json.loads(filter_label(flt)) == expected
    assert filter_label(AuditFilter()) == "{}"


def test_only_the_clinic_admin_exports() -> None:
    assert matrix().allowed("clinic_admin", "FN-AUD-05")
    assert not matrix().allowed("technician", "FN-AUD-05")
