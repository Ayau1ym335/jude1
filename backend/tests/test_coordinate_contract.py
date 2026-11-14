"""
backend/tests/test_coordinate_contract.py

GEO-01 (docs/audit/GEOMETRY_ENGINE_AUDIT.md): бэкенд получает метки в
координатах файла скана. Если скан и метки сдвинуты одинаково (сканер
экспортирует голову не в начале координат), метрики не должны меняться.

Дефект GEO-01 был во viewer (сдвиг модели к началу координат); этот тест
фиксирует бэкенд-половину контракта, чтобы её не сломали при рефакторинге.
"""

import numpy as np
import pytest

from app.services.asymmetry import compute_asymmetry
from app.services.head_metrics import compute_head_metrics
from tests.test_head_metrics import _make_symmetric_head

SCANNER_OFFSET = np.array([120.0, -40.0, 300.0])


def _shifted(mesh, nasion, tl, tr):
    moved = mesh.copy()
    moved.apply_translation(SCANNER_OFFSET)
    return moved, *(list(np.asarray(p) + SCANNER_OFFSET) for p in (nasion, tl, tr))


def test_head_metrics_invariant_to_scanner_offset():
    mesh, nasion, tl, tr = _make_symmetric_head(width=120.0, length=150.0)
    base = compute_head_metrics(mesh, nasion, tl, tr, h_slice=30.0)
    moved = compute_head_metrics(*_shifted(mesh, nasion, tl, tr), h_slice=30.0)

    for key in ("width_mm", "length_mm", "circumference_mm", "diag_a_mm", "diag_b_mm"):
        assert moved[key] == pytest.approx(base[key], abs=0.1), key
    for key in ("cephalic_index", "cvai_percent"):
        assert moved[key] == pytest.approx(base[key], abs=0.05), key


def test_asymmetry_invariant_to_scanner_offset():
    mesh, nasion, tl, tr = _make_symmetric_head(subdivisions=3)
    base = compute_asymmetry(mesh, nasion, tl, tr)
    moved = compute_asymmetry(*_shifted(mesh, nasion, tl, tr))

    assert np.allclose(moved["values"], base["values"], atol=1e-6)
