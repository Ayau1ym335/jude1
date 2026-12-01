"""UT-FN-KVL-03 / PT-FN-KVL-03: connected components (ALG-09; TSK-KVL-03-K).

Completion criterion: a fixture with k extra fragments reports k + 1 components.

ALG-09 uses the edge rule: faces join through a shared undirected edge, not through a shared
vertex. So a bow-tie, or the T3 ``nonmanifold_vertex`` fixture (two spheres touching at one
vertex), is two components. That fixture's ``components_by_faces: 1`` counts connectivity
through shared vertices, which is a different rule.
"""

from collections import defaultdict
import json
import math
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k02_validate import connected_components

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"


def t3(name: str) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    m = decode_mesh((FIXTURES / "T3" / name / "mesh.jarr").read_bytes())
    return m.V, m.F


def with_fragments(k: int) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """A head-sized sphere plus k small separate spheres (synthetic fragments)."""
    v, f = icosphere(3, 75.0)
    vs, fs = [v], [f]
    for i in range(k):
        sv, sf = icosphere(1, 3.0)
        vs.append(sv + np.array([200.0 + 20.0 * i, 0.0, 0.0]))
        fs.append(sf + sum(x.shape[0] for x in vs[:-1]))
    return np.concatenate(vs), np.concatenate(fs)


def oracle(f: NDArray[np.int64]) -> list[int]:
    """Component sizes by BFS over faces sharing an undirected edge (pure Python)."""
    by_edge: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, (a, b, c) in enumerate(f.tolist()):
        for p, q in ((a, b), (b, c), (c, a)):
            if p != q:
                by_edge[(min(p, q), max(p, q))].append(i)
    seen, sizes = set(), []
    for start in range(len(f)):
        if start in seen:
            continue
        stack, size = [start], 0
        seen.add(start)
        while stack:
            g = stack.pop()
            size += 1
            a, b, c = f[g].tolist()
            for p, q in ((a, b), (b, c), (c, a)):
                for h in by_edge.get((min(p, q), max(p, q)), []):
                    if h not in seen:
                        seen.add(h)
                        stack.append(h)
        sizes.append(size)
    return sorted(sizes, reverse=True)


# --- completion criterion ------------------------------------------------------------------------


@pytest.mark.parametrize("k", [0, 1, 2, 5])
def test_completion_criterion_k_fragments_give_k_plus_one(k: int) -> None:
    v, f = with_fragments(k)
    r = connected_components(v, f)
    assert r.components == k + 1
    assert r.items[0].faces == 1280 and all(c.faces == 80 for c in r.items[1:])


def test_completion_criterion_t3_extra_component() -> None:
    v, f = t3("extra_component")
    meta = json.loads((FIXTURES / "T3" / "extra_component.json").read_text())["defects"]
    r = connected_components(v, f)
    assert r.components == meta["components"] == 2
    assert r.items[1].faces == meta["small_component_faces"]


# --- ALG-09 cases --------------------------------------------------------------------------------


def test_two_disjoint_spheres() -> None:
    v, f = t3("ghost_layer")
    assert connected_components(v, f).components == 2


def test_bow_tie_is_two_components() -> None:
    v = np.array([[0.0, 0, 0], [1, 0, 0], [1, 1, 0], [-1, 0, 0], [-1, -1, 0]])
    r = connected_components(v, np.array([[0, 1, 2], [0, 3, 4]], np.int32))
    assert r.components == 2 and r.labels.tolist() == [0, 1]  # equal size: smaller face id first
    v2, f2 = t3("nonmanifold_vertex")
    assert connected_components(v2, f2).components == 2  # edge rule, not vertex connectivity


def test_non_manifold_edge_still_connects() -> None:
    v, f = t3("nonmanifold_edge")
    assert connected_components(v, f).components == 1


def test_area_bbox_and_json() -> None:
    v = np.array([[0.0, 0, 0], [3, 0, 0], [0, 4, 0], [10, 10, 10], [11, 10, 10], [10, 12, 10]])
    r = connected_components(v, np.array([[0, 1, 2], [3, 4, 5]], np.int32))
    big, small = r.items
    assert (big.area_mm2, big.bbox_min, big.bbox_max) == (6.0, (0.0, 0.0, 0.0), (3.0, 4.0, 0.0))
    assert small.area_mm2 == 1.0 and small.bbox_min == (10.0, 10.0, 10.0)
    doc = r.as_json()
    assert doc["components"] == 2 and doc["items"][0] == {
        "id": 0,
        "faces": 1,
        "area_mm2": 6.0,
        "bbox": [[0.0, 0.0, 0.0], [3.0, 4.0, 0.0]],
    }


def test_sphere_area_matches_the_mesh() -> None:
    v, f = with_fragments(0)
    (c,) = connected_components(v, f).items
    assert c.area_mm2 < 4 * math.pi * 75.0**2 and c.area_mm2 > 0.99 * 4 * math.pi * 75.0**2


def test_index_degenerate_faces_belong_to_some_component() -> None:
    v, f = t3("degenerate_faces")
    r = connected_components(v, f)
    assert sum(c.faces for c in r.items) == f.shape[0]
    assert sorted(c.faces for c in r.items) == sorted(oracle(f.astype(np.int64)))


def test_empty_and_contract() -> None:
    assert connected_components(np.zeros((0, 3)), np.zeros((0, 3), np.int32)).components == 0
    with pytest.raises(KernelContractError):
        connected_components(np.zeros((3, 3)), np.array([[0, 1, 3]]))
    with pytest.raises(KernelContractError):
        connected_components(np.zeros((3, 2)), np.zeros((1, 3), np.int32))


# --- invariants ----------------------------------------------------------------------------------


@settings(max_examples=150, deadline=None)
@given(st.data())
def test_property_matches_the_oracle_and_ignores_face_order(data: st.DataObject) -> None:
    n = data.draw(st.integers(3, 12))
    tri = st.lists(st.integers(0, n - 1), min_size=3, max_size=3)
    f = np.array(data.draw(st.lists(tri, min_size=1, max_size=15)), np.int64)
    v = np.arange(3 * n, dtype=np.float64).reshape(n, 3)
    r = connected_components(v, f)
    assert [c.faces for c in r.items] == oracle(f)
    assert sum(c.faces for c in r.items) == f.shape[0]
    perm = data.draw(st.permutations(range(f.shape[0])))
    rp = connected_components(v, f[list(perm)])
    assert [c.faces for c in rp.items] == [c.faces for c in r.items]
    # labels are ordered by (-faces, smallest face id): sizes never increase
    assert all(a.faces >= b.faces for a, b in zip(r.items, r.items[1:], strict=False))


def test_equal_sizes_are_ordered_by_smallest_face_id() -> None:
    # A = faces {0, 3} (strip 0-1-2-3), B = faces {1, 2} (strip 4-5-6-7): interleaved
    v = np.arange(24, dtype=np.float64).reshape(8, 3)
    f = np.array([[0, 1, 2], [4, 5, 6], [5, 7, 6], [1, 3, 2]], np.int32)
    r = connected_components(v, f)
    assert r.labels.tolist() == [0, 1, 1, 0]
    assert [c.first_face for c in r.items] == [0, 1]
