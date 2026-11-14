import numpy as np
import trimesh
from pygeodesic import geodesic


def _path(
    geoalg: geodesic.PyGeodesicAlgorithmExact, source: int, target: int
) -> np.ndarray:
    """
    Путь по поверхности от source к target, shape (N, 3).

    pygeodesic.geodesicDistance возвращает путь в обратном порядке
    (от target к source) — разворачиваем (GEO-02).
    """
    _, path = geoalg.geodesicDistance(source, target)
    return np.asarray(path)[::-1]


def compute_geodesic_path(
    mesh: trimesh.Trimesh, source_vertex_idx: int, target_vertex_idx: int
) -> np.ndarray:
    """
    Вычисляет кратчайший путь по поверхности mesh между двумя вершинами.
    Возвращает np.ndarray формы (N, 3), первая точка — source, последняя — target.
    """
    geoalg = geodesic.PyGeodesicAlgorithmExact(mesh.vertices, mesh.faces)
    return _path(geoalg, source_vertex_idx, target_vertex_idx)


def compute_geodesic_curve_through_points(
    mesh: trimesh.Trimesh, vertex_indices: list[int]
) -> np.ndarray:
    """
    Строит непрерывную кривую по поверхности через последовательность опорных точек.
    Кривая начинается в первой опорной точке и заканчивается в последней.
    """
    if len(vertex_indices) < 2:
        raise ValueError("Нужно минимум 2 опорные точки для построения кривой")

    # Инициализация алгоритма дорогая — один раз на всю кривую.
    geoalg = geodesic.PyGeodesicAlgorithmExact(mesh.vertices, mesh.faces)

    full_path = []
    for i in range(len(vertex_indices) - 1):
        segment = _path(geoalg, vertex_indices[i], vertex_indices[i + 1])
        if i > 0:
            # Первая точка сегмента совпадает с последней точкой предыдущего.
            segment = segment[1:]
        full_path.append(segment)

    return np.concatenate(full_path, axis=0)


def find_nearest_vertex_index(mesh: trimesh.Trimesh, point: list[float]) -> int:
    """Находит индекс ближайшей вершины mesh к заданной 3D-точке."""
    point_arr = np.array(point).reshape(1, 3)
    distances = np.linalg.norm(mesh.vertices - point_arr, axis=1)
    return int(np.argmin(distances))
