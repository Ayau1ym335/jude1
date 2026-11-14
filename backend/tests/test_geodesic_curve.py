"""
Unit-тесты для app.services.geodesic_curve.

Запуск из корня backend/:
    python -m pytest tests/test_geodesic_curve.py -v
"""

import numpy as np
import pytest
import trimesh

from app.services.geodesic_curve import (
    compute_geodesic_curve_through_points,
    find_nearest_vertex_index,
)


@pytest.fixture(scope="module")
def icosphere():
    """Икосфера для всех тестов модуля (создаётся один раз)."""
    return trimesh.creation.icosphere()


class TestComputeGeodesicCurveThroughPoints:
    def test_three_points_returns_nonempty_array(self, icosphere):
        mesh = icosphere
        n = len(mesh.vertices)
        # три равномерно распределённых вершины
        indices = [0, n // 3, 2 * n // 3]

        result = compute_geodesic_curve_through_points(mesh, indices)

        assert isinstance(result, np.ndarray), "Результат должен быть np.ndarray"
        assert result.ndim == 2, "Массив должен быть 2D"
        assert result.shape[1] == 3, "Каждая точка должна иметь 3 координаты"
        assert len(result) > 0, "Результат не должен быть пустым"

    def test_three_points_no_gaps(self, icosphere):
        """Проверяет, что кривая не имеет разрывов — соседние точки не слишком далеко."""
        mesh = icosphere
        n = len(mesh.vertices)
        indices = [0, n // 3, 2 * n // 3]

        result = compute_geodesic_curve_through_points(mesh, indices)

        # Максимальное расстояние между соседними точками пути
        diffs = np.linalg.norm(np.diff(result, axis=0), axis=1)
        # Икосфера радиуса ~1, разрыв не должен превышать диаметр сферы
        assert np.all(diffs < 2.0), f"Обнаружен разрыв в кривой: max={diffs.max():.4f}"

    def test_one_point_raises_value_error(self, icosphere):
        with pytest.raises(ValueError, match="минимум 2"):
            compute_geodesic_curve_through_points(icosphere, [0])

    def test_two_points_returns_valid_path(self, icosphere):
        mesh = icosphere
        result = compute_geodesic_curve_through_points(
            mesh, [0, len(mesh.vertices) // 2]
        )

        assert isinstance(result, np.ndarray)
        assert result.shape[1] == 3
        assert len(result) > 2, "Путь должен содержать более 2 точек"


class TestFindNearestVertexIndex:
    def test_exact_vertex_returns_correct_index(self, icosphere):
        mesh = icosphere
        target_idx = 42
        point = mesh.vertices[target_idx].tolist()

        result = find_nearest_vertex_index(mesh, point)

        assert result == target_idx, f"Ожидался индекс {target_idx}, получен {result}"

    def test_returns_int(self, icosphere):
        result = find_nearest_vertex_index(icosphere, [0.0, 0.0, 1.0])
        assert isinstance(result, int)

    def test_result_in_valid_range(self, icosphere):
        mesh = icosphere
        result = find_nearest_vertex_index(mesh, [0.5, 0.5, 0.5])
        assert 0 <= result < len(mesh.vertices)


# ─── GEO-02: порядок и непрерывность кривой (docs/audit/GEOMETRY_ENGINE_AUDIT.md) ──


@pytest.fixture(scope="module")
def head_sphere():
    """Сфера радиуса 80 мм — масштаб головы младенца."""
    return trimesh.creation.icosphere(subdivisions=3, radius=80.0)


def _max_edge(mesh: trimesh.Trimesh) -> float:
    return float(mesh.edges_unique_length.max())


class TestCurveOrderAndContinuity:
    ANCHORS = [0, 100, 300]

    def test_starts_at_first_and_ends_at_last_anchor(self, head_sphere):
        curve = compute_geodesic_curve_through_points(head_sphere, self.ANCHORS)
        np.testing.assert_allclose(curve[0], head_sphere.vertices[self.ANCHORS[0]])
        np.testing.assert_allclose(curve[-1], head_sphere.vertices[self.ANCHORS[-1]])

    def test_passes_anchors_in_order(self, head_sphere):
        curve = compute_geodesic_curve_through_points(head_sphere, self.ANCHORS)
        positions = []
        for idx in self.ANCHORS:
            d = np.linalg.norm(curve - head_sphere.vertices[idx], axis=1)
            assert d.min() < 1e-6, f"опорная точка {idx} отсутствует в кривой"
            positions.append(int(np.argmin(d)))
        assert positions == sorted(positions)

    def test_no_jumps_longer_than_an_edge(self, head_sphere):
        curve = compute_geodesic_curve_through_points(head_sphere, self.ANCHORS)
        steps = np.linalg.norm(np.diff(curve, axis=0), axis=1)
        assert steps.max() <= 1.5 * _max_edge(head_sphere), (
            f"разрыв кривой {steps.max():.1f} мм"
        )

    def test_two_point_curve_runs_source_to_target(self, head_sphere):
        curve = compute_geodesic_curve_through_points(head_sphere, [5, 200])
        np.testing.assert_allclose(curve[0], head_sphere.vertices[5])
        np.testing.assert_allclose(curve[-1], head_sphere.vertices[200])

    def test_length_close_to_sum_of_segment_geodesics(self, head_sphere):
        from pygeodesic import geodesic

        algo = geodesic.PyGeodesicAlgorithmExact(
            head_sphere.vertices, head_sphere.faces
        )
        expected = sum(
            algo.geodesicDistance(a, b)[0]
            for a, b in zip(self.ANCHORS, self.ANCHORS[1:])
        )
        curve = compute_geodesic_curve_through_points(head_sphere, self.ANCHORS)
        length = np.linalg.norm(np.diff(curve, axis=0), axis=1).sum()
        assert length == pytest.approx(expected, rel=0.01)
