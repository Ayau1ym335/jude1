"""
backend/tests/test_asymmetry_vertex_layout.py

GEO-03 (docs/audit/GEOMETRY_ENGINE_AUDIT.md): значения карты асимметрии
должны совпадать по числу и порядку с вершинами, которые строит viewer.

Раскладка вершин three.js (проверено на STLLoader/PLYLoader/OBJLoader 0.185
на тех же файлах):
  STL — неиндексированная геометрия, 3 вершины на грань в порядке файла;
  PLY — индексированная, вершины в порядке файла;
  OBJ — неиндексированная, по вершине на угол каждой грани в порядке граней.

Тест проходит через реальный эндпоинт и реальный загрузчик mesh;
подменены только скачивание из Storage и запросы к БД.
"""

import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient

from app.main import app
from tests.db_override import use_db
from tests.fake_supabase import FakeDb

NASION = [0.0, 75.0, 0.0]
TRAGUS_LEFT = [-60.0, 0.0, 0.0]
TRAGUS_RIGHT = [60.0, 0.0, 0.0]


def _asymmetric_head() -> trimesh.Trimesh:
    """Сфера с уплощённым правым затылком — значения различаются по вершинам."""
    mesh = trimesh.creation.icosphere(subdivisions=3, radius=70.0)
    v = mesh.vertices.copy()
    flat = (v[:, 0] > 20) & (v[:, 1] < -20)
    v[flat] *= 0.92
    return trimesh.Trimesh(vertices=v, faces=mesh.faces, process=False)


def _viewer_vertices(mesh: trimesh.Trimesh, ext: str) -> np.ndarray:
    """Позиции вершин в том порядке, в котором их строит three.js."""
    if ext == "ply":
        return mesh.vertices
    return mesh.vertices[mesh.faces.reshape(-1)]


def _fake_db(scan_id: str, file_url: str) -> FakeDb:
    """Скан и его унаследованные ориентиры уровня скана (запрос без version_id)."""
    return FakeDb(
        {
            "head_landmarks": [
                {
                    "scan_id": scan_id,
                    "version_id": None,
                    "nasion": NASION,
                    "tragus_left": TRAGUS_LEFT,
                    "tragus_right": TRAGUS_RIGHT,
                }
            ],
            "scans": [{"id": scan_id, "file_url": file_url}],
        }
    )


@pytest.mark.parametrize("ext", ["stl", "ply", "obj"])
def test_asymmetry_values_follow_viewer_vertex_layout(ext, tmp_path):
    mesh = _asymmetric_head()
    source = tmp_path / f"head.{ext}"
    mesh.export(source)
    file_url = f"clinics/{uuid4()}/patients/{uuid4()}/{uuid4()}.{ext}"
    scan_id = str(uuid4())

    def fake_download(url, db=None):
        tmp = Path(tempfile.mkdtemp()) / f"scan.{ext}"
        shutil.copy(source, tmp)
        return str(tmp)

    with (
        use_db(_fake_db(scan_id, file_url)),
        patch("app.services.mesh_loader.download_scan_file_to_tempfile", fake_download),
        patch("app.services.mesh_loader.get_supabase", return_value=MagicMock()),
    ):
        resp = TestClient(app).post(
            "/geometry/asymmetry-map", json={"scan_id": scan_id}
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    expected = _viewer_vertices(mesh, ext)
    assert len(data["values"]) == len(expected)
    assert data["vertex_count"] == len(expected)

    # Одинаковые позиции (дубли вершин STL/OBJ) получают одинаковые значения,
    # а значения следуют за позициями: уплощённая зона — отрицательная.
    values = np.asarray(data["values"])
    flat = (expected[:, 0] > 20) & (expected[:, 1] < -20)
    assert values[flat].mean() < -1.0
    assert abs(values[~flat & (expected[:, 0] < -20)].mean()) < values[flat].std() + 2.0

    _, inverse = trimesh.grouping.unique_rows(expected)
    for group in range(min(inverse.max() + 1, 50)):
        assert np.ptp(values[inverse == group]) < 1e-9
