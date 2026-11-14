"""
backend/tests/test_scan_storage_keys.py

SEC-03 / SEC-04 (docs/audit/DATABASE_AND_SECURITY_AUDIT.md):
- file_url — только ключ объекта в бакете scan-files внутри папки клиники
  пользователя; внешние URL запрещены (SSRF);
- бэкенд никогда не скачивает файлы по произвольному HTTP-адресу.
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.auth import CurrentUser
from app.core.exceptions import PermissionDeniedError
from app.schemas.scan import ScanCreate
from app.services.mesh_loader import download_scan_file_to_tempfile

CLINIC = uuid4()
PATIENT = uuid4()


def _key(clinic=CLINIC, name="scan.stl") -> str:
    return f"clinics/{clinic}/patients/{PATIENT}/{name}"


def _payload(file_url: str) -> dict:
    return {"patient_id": str(PATIENT), "file_url": file_url, "file_format": "stl"}


@pytest.mark.parametrize(
    "bad",
    [
        "http://169.254.169.254/latest/meta-data",
        "https://example.com/scan.stl",
        f"clinics/{CLINIC}/../{uuid4()}/scan.stl",
        f"{PATIENT}/scan.stl",
        "clinics/not-a-uuid/scan.stl",
        _key(name="scan.exe"),
        "/" + _key(),
    ],
)
def test_scan_create_rejects_non_storage_keys(bad):
    with pytest.raises(ValidationError):
        ScanCreate(**_payload(bad))


def test_scan_create_accepts_clinic_key():
    assert ScanCreate(**_payload(_key())).file_url == _key()


def test_create_scan_rejects_other_clinics_folder():
    from app.api.scans import create_scan

    user = CurrentUser(id=uuid4(), clinic_id=CLINIC, access_token="t")
    db = MagicMock()
    payload = ScanCreate(**_payload(_key(clinic=uuid4())))

    with pytest.raises(PermissionDeniedError):
        create_scan(payload, user=user, db=db)
    db.table.return_value.insert.assert_not_called()


def test_download_refuses_http_urls():
    db = MagicMock()
    with patch("app.services.mesh_loader.httpx", create=True) as httpx_mock:
        with pytest.raises(ValueError):
            download_scan_file_to_tempfile("http://10.0.0.1/admin", db=db)
        httpx_mock.Client.assert_not_called()
    db.storage.from_.assert_not_called()
