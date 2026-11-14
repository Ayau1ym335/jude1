"""
Backend целиком на локальном Supabase (TEST-05): FastAPI → PostgREST/Storage
с настоящими JWT, RLS и GRANT. Сценарии на уровне API:

  S1 первичный приём: пациент → файл скана в Storage → POST /scans →
     worker проверяет скан → проект с корневой версией → ориентиры →
     серверное измерение → линия обрезки;
  S3 повторный визит: второй скан того же пациента → второе измерение →
     история из двух визитов;
  изоляция: пользователь другой клиники получает 404 на всё.

Нужны SUPABASE_DB_URL, SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY
(CI берёт их из `supabase status -o env`). Данные создаются и удаляются тестом.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from dataclasses import dataclass

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.golden.corpus import CASES, build

API_URL = os.environ.get("SUPABASE_URL", "http://127.0.0.1:54321")
ANON_KEY = os.environ.get("SUPABASE_ANON_KEY")
SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
PASSWORD = "synthetic-Passw0rd!"

pytestmark = pytest.mark.skipif(
    not (ANON_KEY and SERVICE_KEY),
    reason="нужны SUPABASE_ANON_KEY и SUPABASE_SERVICE_ROLE_KEY локального Supabase",
)


@dataclass
class Account:
    user_id: str
    clinic_id: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def _admin() -> httpx.Client:
    return httpx.Client(
        base_url=API_URL,
        headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"},
        timeout=30,
    )


def _create_account(conn, label: str) -> Account:
    email = f"{label}-{uuid.uuid4().hex[:8]}@example.test"
    with _admin() as admin:
        resp = admin.post(
            "/auth/v1/admin/users",
            json={"email": email, "password": PASSWORD, "email_confirm": True},
        )
        resp.raise_for_status()
        user_id = resp.json()["id"]
    clinic_id = conn.execute(
        "insert into clinics (name) values (%s) returning id::text",
        (f"Synthetic clinic {label}",),
    ).fetchone()[0]
    conn.execute(
        "insert into user_profiles (user_id, clinic_id, role) values (%s, %s, 'technician')",
        (user_id, clinic_id),
    )
    conn.commit()
    with httpx.Client(base_url=API_URL, headers={"apikey": ANON_KEY}, timeout=30) as c:
        token = c.post(
            "/auth/v1/token?grant_type=password",
            json={"email": email, "password": PASSWORD},
        ).json()["access_token"]
    return Account(user_id, clinic_id, token)


def _cleanup(conn, accounts: list[Account]) -> None:
    from app.core.database import get_supabase

    conn.rollback()
    clinics = [a.clinic_id for a in accounts]
    patients = "select id from patients where clinic_id = any(%(c)s::uuid[])"
    scans = f"select id from scans where patient_id in ({patients})"
    projects = f"select id from projects where patient_id in ({patients})"
    versions = f"select id from project_versions where project_id in ({projects})"
    files = [
        path
        for row in conn.execute(
            f"select file_url, preview_mesh_url from scans where id in ({scans})",
            {"c": clinics},
        )
        for path in row
        if path
    ]
    for sql in (
        "delete from audit_events where clinic_id = any(%(c)s::uuid[])",
        f"delete from jobs where (payload->>'scan_id')::uuid in ({scans})",
        f"delete from head_measurements where patient_id in ({patients})",
        f"delete from trim_lines where version_id in ({versions})",
        f"delete from head_landmarks where scan_id in ({scans})",
        f"delete from head_zones where project_id in ({projects})",
        f"update project_versions set parent_version_id = null "
        f"where project_id in ({projects})",
        f"delete from project_versions where project_id in ({projects})",
        f"delete from projects where patient_id in ({patients})",
        f"delete from scans where patient_id in ({patients})",
        "delete from patients where clinic_id = any(%(c)s::uuid[])",
        "delete from user_profiles where clinic_id = any(%(c)s::uuid[])",
        "delete from clinics where id = any(%(c)s::uuid[])",
    ):
        conn.execute(sql, {"c": clinics})
    conn.commit()
    if files:
        get_supabase().storage.from_("scan-files").remove(files)
    with _admin() as admin:
        for a in accounts:
            admin.delete(f"/auth/v1/admin/users/{a.user_id}")


@pytest.fixture(scope="module")
def stack():
    """Приложение, настроенное на локальный Supabase, и два пользователя разных клиник."""
    import psycopg

    from app.core import database
    from app.core.config import get_settings

    os.environ.update(
        {
            "SUPABASE_URL": API_URL,
            "SUPABASE_ANON_KEY": ANON_KEY,
            "SUPABASE_SERVICE_ROLE_KEY": SERVICE_KEY,
        }
    )
    get_settings.cache_clear()
    database._client = None

    from app.main import app

    conn = psycopg.connect(os.environ["SUPABASE_DB_URL"])
    accounts: list[Account] = []
    try:
        accounts = [_create_account(conn, "a"), _create_account(conn, "b")]
        yield TestClient(app), accounts[0], accounts[1], conn
    finally:
        _cleanup(conn, accounts)
        conn.close()
        get_settings.cache_clear()
        database._client = None


def _upload_scan(account: Account, patient_id: str, case_name: str) -> str:
    """Как фронтенд: файл в папку клиники Storage с JWT пользователя."""
    from app.core.database import get_user_supabase

    case = next(c for c in CASES if c.name == case_name)
    mesh, _ = build(case)
    with tempfile.NamedTemporaryFile(suffix=".stl", delete=False) as f:
        path = f.name
    mesh.export(path)
    with open(path, "rb") as f:
        data = f.read()
    os.unlink(path)
    key = f"clinics/{account.clinic_id}/patients/{patient_id}/{case_name}-{uuid.uuid4().hex[:6]}.stl"
    get_user_supabase(account.token).storage.from_("scan-files").upload(
        key, data, {"content-type": "model/stl"}
    )
    return key


def _register_and_validate(client, account: Account, patient_id: str, key: str) -> str:
    from app.worker import run_once

    resp = client.post(
        "/scans",
        headers=account.headers,
        json={"patient_id": patient_id, "file_url": key, "file_format": "stl"},
    )
    assert resp.status_code == 201, resp.text
    scan_id = resp.json()["id"]
    for _ in range(5):
        if not run_once():
            break
    scan = client.get(f"/scans/{scan_id}", headers=account.headers).json()
    assert scan["validation_status"] == "valid", scan
    return scan_id


def _project_with_landmarks(
    client, account: Account, patient_id: str, scan_id: str, case_name: str
):
    resp = client.post(
        "/projects",
        headers=account.headers,
        json={"patient_id": patient_id, "scan_id": scan_id},
    )
    assert resp.status_code == 201, resp.text
    project_id = resp.json()["id"]
    versions = client.get(f"/projects/{project_id}/versions", headers=account.headers)
    assert versions.status_code == 200, versions.text
    version_id = versions.json()[0]["id"]

    _, landmarks = build(next(c for c in CASES if c.name == case_name))
    resp = client.put(
        f"/versions/{version_id}/landmarks", headers=account.headers, json=landmarks
    )
    assert resp.status_code in (200, 201), resp.text
    return project_id, version_id


def test_s1_intake_and_s3_follow_up_visit(stack):
    client, a, b, conn = stack

    # ── S1: первичный приём ────────────────────────────────────────────────
    resp = client.post(
        "/patients",
        headers=a.headers,
        json={"anonymized_identifier": f"SYN-{uuid.uuid4().hex[:8]}", "side": "right"},
    )
    assert resp.status_code == 201, resp.text
    patient = resp.json()
    assert patient["clinic_id"] == a.clinic_id

    key1 = _upload_scan(a, patient["id"], "plagio_right_6mm_posed")
    scan1 = _register_and_validate(client, a, patient["id"], key1)
    project1, version1 = _project_with_landmarks(
        client, a, patient["id"], scan1, "plagio_right_6mm_posed"
    )

    resp = client.post(f"/versions/{version1}/measurements", headers=a.headers, json={})
    assert resp.status_code == 201, resp.text
    first = resp.json()
    # Скан смещён и повёрнут — числа как у эталона в начале координат (GEO-01).
    assert first["cvai_percent"] == pytest.approx(3.06, abs=0.05)
    assert first["params"]["cvai_denominator"] == "max"

    resp = client.post(
        "/trim-lines",
        headers=a.headers,
        json={
            "version_id": version1,
            "line_type": "forehead",
            "anchor_points": [[0, 70, 40], [30, 60, 40]],
            "curve_points": [[0, 70, 40], [15, 66, 40], [30, 60, 40]],
        },
    )
    assert resp.status_code == 201, resp.text

    # ── S3: повторный визит — симметричная голова ──────────────────────────
    key2 = _upload_scan(a, patient["id"], "sym_120x150")
    scan2 = _register_and_validate(client, a, patient["id"], key2)
    _, version2 = _project_with_landmarks(
        client, a, patient["id"], scan2, "sym_120x150"
    )
    resp = client.post(f"/versions/{version2}/measurements", headers=a.headers, json={})
    assert resp.status_code == 201, resp.text

    history = client.get(f"/patients/{patient['id']}/measurements", headers=a.headers)
    assert history.status_code == 200, history.text
    cvai = sorted(round(m["cvai_percent"], 1) for m in history.json()["items"])
    assert cvai == [0.0, 3.1]

    # ── Изоляция клиник ────────────────────────────────────────────────────
    for path in (
        f"/patients/{patient['id']}",
        f"/scans/{scan1}",
        f"/projects/{project1}",
        f"/versions/{version1}/landmarks",
        f"/trim-lines/{version1}",
    ):
        resp = client.get(path, headers=b.headers)
        assert resp.status_code == 404 or resp.json() == [], (path, resp.text)
    resp = client.post(f"/versions/{version1}/measurements", headers=b.headers, json={})
    assert resp.status_code == 404, resp.text
    listing = client.get("/patients", headers=b.headers).json()
    assert listing["total"] == 0

    # ── Журнал аудита записан backend-ом (Q10) ─────────────────────────────
    actions = {
        r[0]
        for r in conn.execute(
            "select action from audit_events where clinic_id = %s", (a.clinic_id,)
        )
    }
    conn.rollback()
    assert {"read", "create"} <= actions


def test_unauthenticated_requests_rejected(stack):
    client, *_ = stack
    assert client.get("/patients").status_code == 401
    assert (
        client.get("/patients", headers={"Authorization": "Bearer junk"}).status_code
        == 401
    )
