"""
backend/tests/test_tenancy.py

SEC-02 / SEC-05 (docs/audit/DATABASE_AND_SECURITY_AUDIT.md):
- clinic_id пользователя берётся из user_profiles, а не из тела запроса;
- запросы пользователя идут через клиент с его JWT (RLS), а не service role.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.auth import CurrentUser, get_current_user
from app.core.database import get_user_supabase
from app.schemas.patient import PatientCreate

CLINIC_A = uuid4()
CLINIC_B = uuid4()


def _user(clinic_id=CLINIC_A) -> CurrentUser:
    return CurrentUser(
        id=uuid4(),
        email="tech@clinic-a.ru",
        role="technician",
        clinic_id=clinic_id,
        access_token="user-jwt",
    )


def _insert_db(row: dict) -> MagicMock:
    db = MagicMock()
    db.table.return_value.insert.return_value.execute.return_value.data = [row]
    return db


def _patient_row(clinic_id) -> dict:
    return {
        "id": str(uuid4()),
        "clinic_id": str(clinic_id),
        "anonymized_identifier": "P-2026-0001",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


# ─── get_current_user ─────────────────────────────────────────────────────────


def test_current_user_carries_clinic_and_token():
    user_id = uuid4()
    service_db = MagicMock()
    service_db.auth.get_user.return_value = SimpleNamespace(
        user=SimpleNamespace(id=str(user_id), email="a@b.ru")
    )
    profile = service_db.table.return_value.select.return_value.eq.return_value
    profile.maybe_single.return_value.execute.return_value.data = {
        "role": "technician",
        "clinic_id": str(CLINIC_A),
    }
    creds = SimpleNamespace(scheme="Bearer", credentials="user-jwt")

    with patch("app.core.auth.get_supabase", return_value=service_db):
        user = get_current_user(creds)

    assert user.id == user_id
    assert user.clinic_id == CLINIC_A
    assert user.role == "technician"
    assert user.access_token == "user-jwt"


def test_access_token_not_serialized():
    assert "access_token" not in _user().model_dump()
    assert "user-jwt" not in repr(_user())


# ─── user-scoped client ───────────────────────────────────────────────────────


def test_user_client_sends_user_jwt_with_anon_key(monkeypatch):
    from app.core.config import Settings

    settings = Settings(supabase_url="http://localhost:54321", supabase_anon_key="anon")
    monkeypatch.setattr("app.core.database.get_settings", lambda: settings)
    client = get_user_supabase("user-jwt")
    assert client.options.headers["Authorization"] == "Bearer user-jwt"
    assert client.postgrest.session.headers["Authorization"] == "Bearer user-jwt"


def test_user_client_requires_token():
    with pytest.raises(HTTPException) as exc:
        get_user_supabase("")
    assert exc.value.status_code == 401


# ─── POST /patients ───────────────────────────────────────────────────────────


def test_create_patient_uses_clinic_from_profile():
    from app.api.patients import create_patient

    db = _insert_db(_patient_row(CLINIC_A))
    payload = PatientCreate(anonymized_identifier="P-2026-0001")

    create_patient(payload, user=_user(), db=db)

    inserted = db.table.return_value.insert.call_args[0][0]
    assert inserted["clinic_id"] == str(CLINIC_A)


def test_create_patient_rejects_foreign_clinic_in_payload():
    from app.api.patients import create_patient

    db = _insert_db(_patient_row(CLINIC_B))
    payload = PatientCreate(anonymized_identifier="P-2026-0001", clinic_id=CLINIC_B)

    with pytest.raises(HTTPException) as exc:
        create_patient(payload, user=_user(), db=db)
    assert exc.value.status_code == 403
    db.table.return_value.insert.assert_not_called()


def test_create_patient_requires_clinic_membership():
    from app.api.patients import create_patient

    db = _insert_db(_patient_row(CLINIC_A))
    payload = PatientCreate(anonymized_identifier="P-2026-0001")

    with pytest.raises(HTTPException) as exc:
        create_patient(payload, user=_user(clinic_id=None), db=db)
    assert exc.value.status_code == 403


# ─── routers use the user-scoped client, not the service role ────────────────


def test_list_patients_does_not_use_service_role():
    from app.api.patients import list_patients

    db = MagicMock()
    result = db.table.return_value.select.return_value.range.return_value.execute
    result.return_value.data = []
    result.return_value.count = 0

    with patch("app.services.patient.get_supabase") as service:
        list_patients(user=_user(), limit=20, offset=0, db=db)
        service.assert_not_called()
    db.table.assert_called_with("patients")
