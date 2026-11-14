"""
backend/tests/test_golden_corpus.py

Эталонный набор геометрии (TEST-07, tests/golden/corpus.py):
1. регрессия — результаты совпадают с expected.json;
2. аналитика — для эллипсоидов CI = W/L, окружность = периметр эллипса
   (Рамануджан), CVAI = 0;
3. инвариантность — смещение/поворот скана и единицы файла (см, м)
   не меняют результат (GEO-01, Q6).

Если результат изменился намеренно: `python -m tests.golden.corpus --update`
и новая ALGORITHM_VERSION в app/services/head_metrics.py.
"""

import math
from functools import lru_cache

import pytest

from app.services.head_metrics import ALGORITHM_VERSION
from tests.golden.corpus import CASES, METRIC_FIELDS, TEXT_FIELDS, load_expected, run

TOL = 0.05  # мм и % — округление результата до 0.01 плюс платформенные различия
BY_NAME = {c.name: c for c in CASES}


@lru_cache(maxsize=None)
def result(name: str) -> dict:
    return run(BY_NAME[name])


def test_expected_matches_algorithm_version():
    expected = load_expected()
    assert expected["algorithm_version"] == ALGORITHM_VERSION, (
        "ALGORITHM_VERSION изменилась — перегенерируйте эталон "
        "(python -m tests.golden.corpus --update) и проверьте diff expected.json"
    )
    assert set(expected["cases"]) == set(BY_NAME)


@pytest.mark.parametrize("name", list(BY_NAME))
def test_regression_against_expected(name):
    expected = load_expected()["cases"][name]
    actual = result(name)
    assert actual["mesh_sha"] == expected["mesh_sha"], (
        "изменился генератор синтетической головы (trimesh/numpy?), а не алгоритм"
    )
    assert actual["detected_units"] == expected["detected_units"]
    for f in METRIC_FIELDS:
        assert actual[f] == pytest.approx(expected[f], abs=TOL), (
            f"{name}.{f}: {actual[f]} ≠ {expected[f]} — изменение алгоритма требует "
            f"новой ALGORITHM_VERSION и обновления эталона"
        )
    for f in TEXT_FIELDS:
        assert actual[f] == expected[f], f"{name}.{f}"


def _ellipse_perimeter(a: float, b: float) -> float:
    return math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b)))


@pytest.mark.parametrize("name", [c.name for c in CASES if "symmetric" in c.tags])
def test_symmetric_ellipsoid_matches_analytic_values(name):
    case, r = BY_NAME[name], result(name)
    assert r["slice_height_mm"] == pytest.approx(case.z_center, abs=2.0)
    assert r["width_mm"] == pytest.approx(case.width, rel=0.005)
    assert r["length_mm"] == pytest.approx(case.length, rel=0.005)
    assert r["cephalic_index"] == pytest.approx(case.width / case.length * 100, abs=0.3)
    perimeter = _ellipse_perimeter(case.width / 2, case.length / 2)
    assert r["circumference_mm"] == pytest.approx(perimeter, rel=0.005)
    assert r["cvai_percent"] == pytest.approx(0.0, abs=0.1)


@pytest.mark.parametrize("name", [c.name for c in CASES if c.same_as])
def test_pose_and_units_do_not_change_result(name):
    reference = result(BY_NAME[name].same_as)
    actual = result(name)
    for f in METRIC_FIELDS:
        assert actual[f] == pytest.approx(reference[f], abs=0.02), f
    for f in TEXT_FIELDS:
        assert actual[f] == reference[f], f


def test_flattened_side_sets_longer_diagonal_and_cvai_grows():
    right, left = result("plagio_right_6mm"), result("plagio_left_10mm")
    assert right["longer_diagonal"] != left["longer_diagonal"]
    assert 0 < right["cvai_percent"] < left["cvai_percent"]
