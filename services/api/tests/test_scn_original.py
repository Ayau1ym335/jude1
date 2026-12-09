"""UT-FN-SCN-12: the pseudonymous download name (TSK-SCN-12-B; SEC-16).

The download itself runs on Postgres: tests/integration/test_scn_original_db.py.
"""

import pytest

from jude_api.domain.scn.original import download_name
from jude_api.platform.authz import matrix


@pytest.mark.parametrize(
    ("fmt", "name", "expected"),
    [
        ("stl_binary", "Иванов.stl", "J-0000000A_scan_1.stl"),  # never the uploaded name
        ("ply_bin_le", "scan.STL", "J-0000000A_scan_1.ply"),  # the content decides
        ("obj", "x", "J-0000000A_scan_1.obj"),
        (None, "Фантом T2.STL", "J-0000000A_scan_1.stl"),  # not parsed yet: the extension
        (None, "head.PLY", "J-0000000A_scan_1.ply"),
        (None, "notes.docx", "J-0000000A_scan_1.bin"),  # unknown: no guess
        (None, "noextension", "J-0000000A_scan_1.bin"),
    ],
)
def test_download_name_is_pseudonymous(fmt: str | None, name: str, expected: str) -> None:
    assert download_name("J-0000000A", 1, fmt, name) == expected


def test_only_technicians_download_originals() -> None:
    assert matrix().allowed("technician", "FN-SCN-12")
    assert not matrix().allowed("clinic_admin", "FN-SCN-12")
