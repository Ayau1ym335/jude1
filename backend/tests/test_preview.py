"""
backend/tests/test_preview.py

GEO-06 (docs/audit/GEOMETRY_ENGINE_AUDIT.md): превью большого скана должно
строиться. trimesh.simplify_quadric_decimation требует пакет
fast_simplification; без него create_preview_mesh молча возвращал None.
"""

import trimesh

from app.services.geometry.preview import create_preview_mesh

TARGET_FACES = 50_000


def test_large_scan_gets_decimated_preview(tmp_path):
    mesh = trimesh.creation.icosphere(subdivisions=6, radius=80.0)  # 81 920 граней
    path = tmp_path / "head.stl"
    mesh.export(path)

    preview = create_preview_mesh(str(path), target_faces=TARGET_FACES)

    assert preview is not None, "превью не построено (нет fast_simplification?)"
    assert 0.8 * TARGET_FACES <= len(preview.faces) <= TARGET_FACES
    # Упрощение сохраняет форму: габариты почти не меняются.
    assert abs(preview.extents.max() - mesh.extents.max()) < 1.0


def test_small_scan_preview_is_original_mesh(tmp_path):
    mesh = trimesh.creation.icosphere(subdivisions=3, radius=80.0)
    path = tmp_path / "head.stl"
    mesh.export(path)

    preview = create_preview_mesh(str(path), target_faces=TARGET_FACES)

    assert preview is not None
    assert len(preview.faces) == len(mesh.faces)
