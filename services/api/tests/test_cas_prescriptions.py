"""UT-FN-CAS-06: prescription type detection and roles (TSK-CAS-06-B; FR-164; IDR-29).

Attaching runs on Postgres: tests/integration/test_cas_prescriptions_db.py.
"""

import pytest

from jude_api.domain.cas.prescriptions import MAX_BYTES, detect_type
from jude_api.platform.authz import matrix
from jude_api.platform.errors import ApiError


@pytest.mark.parametrize(
    ("head", "mime"),
    [(b"%PDF-1.7", "application/pdf"), (b"\xff\xd8\xff\xdb", "image/jpeg"),
     (b"\x89PNG\r\n\x1a\n", "image/png")],
)  # fmt: skip
def test_signatures(head: bytes, mime: str) -> None:
    assert detect_type(head) == mime


@pytest.mark.parametrize("head", [b"", b"%PDF", b"\xff\xd8", b"\x89PN", b"GIF89a", b" %PDF-"])
def test_anything_else_is_unsupported(head: bytes) -> None:
    with pytest.raises(ApiError) as e:
        detect_type(head)
    assert e.value.code == "UNSUPPORTED_TYPE"


def test_limit_and_roles() -> None:
    assert MAX_BYTES == 20_971_520  # IDR-29: 20 MB (MiB), provisional
    for role in ("technician", "clinic_admin"):  # IDR-29 + product owner 2026-12-09
        assert matrix().allowed(role, "FN-CAS-06")
        assert matrix().allowed(role, "FN-CAS-07")
