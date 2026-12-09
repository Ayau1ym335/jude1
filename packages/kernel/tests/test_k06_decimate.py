"""UT-FN-KOP-03: decimate as a recorded op, ``cleanup.decimate`` (TSK-KOP-03-K; ALG-17, ALG-41;
FR-022, NFR-03; IDR-25).

Completion criterion: output count within ±1 % of the target; displacement reported; output
manifold. ALG-17: a planar grid decimates to 2 triangles with zero error; the output is
manifold when the input is and the Euler characteristic (genus) is kept. Negative test:
TARGET_NOT_REACHED. Synthetic geometry only.
"""

import dataclasses
from typing import Any

import numpy as np
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import Frame, MeshArrays, OpStatus, run
from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.registry import REGISTRY
from jude_kernel.k02_validate.topology import edge_topology, non_manifold_vertex_mask
from jude_kernel.k02_validate.winding import orientation
from jude_kernel.k06_ops import decimate as dec
from jude_kernel.k06_ops.decimate import TARGET_NOT_REACHED, decimate
from jude_kernel.k07_compare.deviation import one_sided_hausdorff
from jude_kernel.k08_replay import validate_params
from jude_kernel.shared.bvh import build_bvh

DIGEST = "sha256:" + "d" * 64


def grid(n: int, size: float = 10.0, bump: float = 0.0) -> MeshArrays:
    t = np.linspace(0.0, size, n + 1)
    verts = np.array([(x, y, bump * np.sin(x) * np.cos(y)) for x in t for y in t])
    faces = []
    for i in range(n):
        for j in range(n):
            a = i * (n + 1) + j
            b = a + n + 1
            faces += [(a, b, b + 1), (a, b + 1, a + 1)]
    return MeshArrays.create(verts, np.array(faces), frame=Frame.F_SCAN)


def sphere(level: int = 4) -> MeshArrays:
    v, f = icosphere(level, 75.0)
    return MeshArrays.create(v, f, frame=Frame.F_SCAN)


def tetra() -> MeshArrays:
    v = np.array([[0.0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]])
    f = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    return MeshArrays.create(v, f, frame=Frame.F_SCAN)


# --- completion criterion ------------------------------------------------------------------------


@pytest.mark.parametrize("target", [4000, 1000, 333, 100])
def test_completion_criterion_count_displacement_manifold(target: int) -> None:
    mesh = sphere(4)  # 5120 faces, closed, genus 0
    out = decimate(mesh, target_faces=target)
    assert out.mesh is not None and out.reason_code is None
    r = out.report
    assert abs(out.mesh.n_faces - target) <= max(1, target // 100)  # ±1 %
    assert r["faces"] == out.mesh.n_faces and r["warnings"] == []
    expected = one_sided_hausdorff(out.mesh.V, build_bvh(np.array(mesh.V), np.array(mesh.F)))
    assert (r["max_displacement_mm"], r["rms_displacement_mm"]) == (expected.max, expected.rms)
    assert r["max_displacement_mm"] > 0.0
    topo = edge_topology(out.mesh.V, out.mesh.F)
    assert (topo.non_manifold_edges, topo.non_manifold_vertices, topo.boundary_edges) == (0, 0, 0)
    assert r["euler_before"] == r["euler_after"] == topo.euler_characteristic == 2
    assert orientation(out.mesh.V, out.mesh.F).inconsistent_edges == 0  # no flipped face


def test_planar_grid_decimates_to_two_triangles_with_zero_error() -> None:
    out = decimate(grid(10), target_faces=2)
    assert out.mesh is not None and out.mesh.n_faces == 2
    assert out.report["max_displacement_mm"] == 0.0
    corners = {(0.0, 0.0), (0.0, 10.0), (10.0, 0.0), (10.0, 10.0)}
    assert {(float(x), float(y)) for x, y, _ in out.mesh.V} == corners
    assert out.report["euler_after"] == out.report["euler_before"] == 1


def test_the_boundary_is_kept() -> None:
    mesh = grid(12, bump=0.4)
    out = decimate(mesh, target_faces=60)
    assert out.mesh is not None
    before, after = edge_topology(mesh.V, mesh.F), edge_topology(out.mesh.V, out.mesh.F)
    assert len(after.loops) == len(before.loops) == 1
    assert after.non_manifold_edges == after.non_manifold_vertices == 0
    on_input = {tuple(p) for p in np.asarray(mesh.V)}
    boundary = {int(v) for loop in after.loops for v in loop.vertices}
    for v in boundary:  # boundary vertices stay on input vertices or straight-edge midpoints
        p = tuple(out.mesh.V[v])
        assert p in on_input or p[0] in (0.0, 10.0) or p[1] in (0.0, 10.0)
    corners = {(0.0, 0.0), (0.0, 10.0), (10.0, 0.0), (10.0, 10.0)}
    assert corners <= {(float(x), float(y)) for x, y, _ in out.mesh.V}


# --- warnings, no-ops, locks ---------------------------------------------------------------------


def test_target_not_reached_is_a_warning_with_the_best_result() -> None:
    out = decimate(tetra(), target_faces=2)  # every collapse breaks the link condition
    assert out.mesh is not None and out.mesh.n_faces == 4
    assert out.report["warnings"] == [TARGET_NOT_REACHED] and out.report["decimated"] is True


def test_a_target_at_or_above_the_count_changes_nothing() -> None:
    mesh = sphere(2)
    for target in (mesh.n_faces, mesh.n_faces + 1):
        out = decimate(mesh, target_faces=target)
        assert out.mesh is mesh and out.report["decimated"] is False
        assert out.report["max_displacement_mm"] == 0.0 and out.report["warnings"] == []


def test_non_manifold_places_are_left_alone() -> None:
    mesh = grid(8)
    v = np.vstack([mesh.V, [[5.0, 5.0, 3.0]]])
    a, b = int(mesh.F[40, 0]), int(mesh.F[40, 1])  # an interior edge gets a third face (a fin)
    f = np.vstack([mesh.F, [[a, b, v.shape[0] - 1]]])
    fin = MeshArrays.create(v, f, frame=Frame.F_SCAN)
    locked = np.flatnonzero(non_manifold_vertex_mask(v.shape[0], f))
    assert {a, b} <= set(locked.tolist())
    out = decimate(fin, target_faces=20)
    assert out.mesh is not None
    kept = {tuple(p) for p in np.asarray(out.mesh.V)}
    assert all(tuple(v[i]) in kept for i in locked)
    assert edge_topology(out.mesh.V, out.mesh.F).non_manifold_edges == 1  # still the one fin


def test_tags_and_attributes_follow_their_faces_and_vertices() -> None:
    mesh = sphere(3)
    tags = np.where(np.arange(mesh.n_faces) % 7 == 0, 2, 0).astype(np.uint8)
    scalar = np.asarray(mesh.V)[:, 2].copy()
    tagged = MeshArrays.create(mesh.V, mesh.F, frame=Frame.F_SCAN, face_tags=tags,
                               vertex_attrs={"z0": scalar})  # fmt: skip
    out = decimate(tagged, target_faces=300)
    assert out.mesh is not None and out.mesh.face_tags is not None
    assert set(np.unique(out.mesh.face_tags).tolist()) <= {0, 2}
    z0 = out.mesh.vertex_attrs["z0"]
    assert z0.shape == (out.mesh.n_vertices,)
    assert set(z0.tolist()) <= set(scalar.tolist())  # a survivor keeps its own value


def test_deterministic_and_the_input_is_untouched() -> None:
    mesh = sphere(4)
    v0, f0 = np.array(mesh.V).copy(), np.array(mesh.F).copy()
    a = decimate(mesh, target_faces=700)
    b = decimate(MeshArrays.create(v0.copy(), f0.copy(), frame=Frame.F_SCAN), target_faces=700)
    assert a.mesh is not None and b.mesh is not None
    assert a.mesh.V.tobytes() == b.mesh.V.tobytes() and a.mesh.F.tobytes() == b.mesh.F.tobytes()
    assert a.report == b.report
    assert np.array_equal(mesh.V, v0) and np.array_equal(mesh.F, f0)


# --- the registered op and its contract ----------------------------------------------------------


def test_registered_op() -> None:
    r = run(REGISTRY, "cleanup.decimate", 1, {"mesh": sphere(3)}, {"target_faces": 400},
            validate=validate_params, image_digest=DIGEST)  # fmt: skip
    assert r.status is OpStatus.OK and r.outputs["mesh"].n_faces == 400
    assert r.report["target_faces"] == 400 and r.op_type == "cleanup.decimate"
    for params, code in (({}, "PARAM_NOT_SET"), ({"target_faces": 0}, "PARAM_INVALID"),
                         ({"target_faces": 1.5}, "PARAM_INVALID")):  # fmt: skip
        r = run(REGISTRY, "cleanup.decimate", 1, {"mesh": sphere(1)}, params,
                validate=validate_params, image_digest=DIGEST)  # fmt: skip
        assert (r.status, r.reason_code) == (OpStatus.REJECTED, code)


@pytest.mark.parametrize("target", [0, -3, True, 2.0, "10"])
def test_the_target_is_never_defaulted(target: Any) -> None:
    with pytest.raises(KernelContractError, match="target_faces"):
        decimate(sphere(1), target_faces=target)


# --- each constraint on its own (steps 2 and 4) --------------------------------------------------


class State:
    """The op's working arrays for a small mesh, to ask _plan / _valid directly."""

    def __init__(self, v: Any, f: Any, lock: Any = None) -> None:
        self.V = np.array(v, dtype=np.float64)
        self.F = np.array(f, dtype=np.int64)
        n = self.V.shape[0]
        self.head, _, self.nxt = dec._incidence(self.F, n)
        self.falive = np.ones(self.F.shape[0], np.bool_)
        self.valive = np.ones(n, np.bool_)
        self.lock = np.zeros(n, np.bool_) if lock is None else np.array(lock, np.bool_)
        _, boundary, _ = dec._boundary(self.F)
        self.bnd = np.zeros(n, np.bool_)
        self.bnd[boundary.reshape(-1)] = True
        self.Q = np.zeros((n, 10))

    def plan(self, a: int, b: int) -> tuple[bool, float, int]:
        return dec._plan(a, b, self.V, self.Q, self.F, self.head, self.nxt, self.falive,
                         self.valive, self.lock, self.bnd)  # fmt: skip

    def valid(self, a: int, b: int, p: Any) -> bool:
        return bool(dec._valid(a, b, float(p[0]), float(p[1]), float(p[2]), self.V, self.F,
                               self.head, self.nxt, self.falive))  # fmt: skip

    def pull_to(self, v: int, p: Any) -> None:
        """A point quadric |x - p|² on v: the cheapest placement is the one nearest p."""
        x, y, z = (float(c) for c in p)
        self.Q[v] = [1, 0, 0, -x, 1, 0, -y, 1, -z, x * x + y * y + z * z]


def fan(center_last: bool) -> State:
    """A hexagon fan: six boundary vertices and one interior centre."""
    ring = [(np.cos(t), np.sin(t), 0.0) for t in np.linspace(0, 2 * np.pi, 7)[:-1]]
    if center_last:
        return State([*ring, (0.0, 0.0, 0.0)], [(i, (i + 1) % 6, 6) for i in range(6)])
    return State([(0.0, 0.0, 0.0), *ring], [(0, 1 + i, 1 + (i + 1) % 6) for i in range(6)])


def test_an_interior_edge_collapses_onto_its_boundary_end() -> None:
    s = fan(center_last=True)  # edge (0, 6): a = 0 on the boundary, b = 6 inside
    s.pull_to(6, (0.5, 0.0, 0.0))  # the midpoint would be cheapest
    assert s.plan(0, 6)[0] and s.plan(0, 6)[2] == 0
    s = fan(center_last=False)  # edge (0, 1): a = 0 inside, b = 1 on the boundary
    s.pull_to(0, (0.5, 0.0, 0.0))
    assert s.plan(0, 1)[0] and s.plan(0, 1)[2] == 1


def test_free_placement_prefers_the_earliest_of_equal_costs() -> None:
    s = fan(center_last=True)
    ok, cost, choice = s.plan(0, 1)  # a boundary edge: a, b and mid all cost 0
    assert (ok, cost, choice) == (True, 0.0, 0)
    s.pull_to(1, tuple(s.V[1]))
    assert s.plan(0, 1)[2] == 1  # strictly cheaper wins


def test_an_interior_chord_between_boundary_vertices_never_collapses() -> None:
    s = State([(x, y, 0.0) for x in range(4) for y in range(2)],
              [(0, 2, 3), (0, 3, 1), (2, 4, 5), (2, 5, 3), (4, 6, 7), (4, 7, 5)])  # fmt: skip
    assert s.plan(2, 3)[0] is False  # (2, 3) is interior, both ends on the boundary
    assert s.plan(0, 2)[0] is True  # a boundary edge may


def test_locked_vertices_never_collapse() -> None:
    s = fan(center_last=True)
    assert s.plan(0, 6)[0] is True
    s.lock[6] = True
    assert s.plan(0, 6)[0] is False and s.plan(1, 6)[0] is False


def test_the_link_condition() -> None:
    # a tube whose rings have three vertices: every pair of a ring is joined
    n_rings = 3
    v = [(np.cos(t), np.sin(t), float(r)) for r in range(n_rings)
         for t in np.linspace(0, 2 * np.pi, 4)[:-1]]  # fmt: skip
    f = []
    for r in range(n_rings - 1):
        for i in range(3):
            a, b = 3 * r + i, 3 * r + (i + 1) % 3
            f += [(a, b, b + 3), (a, b + 3, a + 3)]
    s = State(v, f)
    neighbours: dict[int, set[int]] = {k: set() for k in range(len(v))}
    for tri in f:
        for x in tri:
            neighbours[x] |= set(tri) - {x}
    refused = 0
    for a in range(len(v)):
        for b in sorted(neighbours[a]):
            if b <= a:
                continue
            opposite = {sum(t) - a - b for t in f if a in t and b in t}
            common = (neighbours[a] & neighbours[b]) - {a, b}
            if common != opposite:
                assert not s.valid(a, b, (s.V[a] + s.V[b]) / 2), (a, b)
                refused += 1
    assert refused > 0
    # a common neighbour x that is not opposite the edge, lifted so that no face flips: only
    # the link condition refuses (the collapse would stack faces (m, c, x) and (c, m, x))
    lifted = State([(0, 0, 0), (2, 0, 0), (1, 1, 0), (1, -1, 0), (1, 1, 1)],
                   [(0, 1, 2), (1, 0, 3), (0, 2, 4), (2, 1, 4)])  # fmt: skip
    assert not lifted.valid(0, 1, (1.0, 0.0, 0.0))
    t = tetra()  # opposite vertices c, d of every edge are joined: refused too
    st = State(t.V, t.F)
    assert not st.valid(0, 1, st.V[0])


def test_a_collapse_must_leave_a_face() -> None:
    s = State([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    assert not s.valid(0, 1, (0.5, 0.0, 0.0))


def test_no_surviving_face_may_flip_or_become_degenerate() -> None:
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0.5, 0.5, 0)]
    s = State(v, [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)])
    assert s.valid(1, 4, (1.0, 0.0, 0.0))  # onto the corner: every face keeps its side
    assert not s.valid(1, 4, (0.0, 0.5, 0.0))  # face (3, 0, 4) would have zero area
    assert not s.valid(1, 4, (-1.0, 0.5, 0.0))  # and here it would turn over


def test_a_less_manifold_result_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    real = edge_topology
    calls = []

    def fake(v: Any, f: Any) -> Any:
        report = real(v, f)
        calls.append(1)
        if len(calls) % 2 == 0:  # each run checks its input, then its output
            return dataclasses.replace(report, non_manifold_edges=report.non_manifold_edges + 1)
        return report

    monkeypatch.setattr(dec, "edge_topology", fake)
    out = decimate(sphere(2), target_faces=100)
    assert (out.mesh, out.reason_code) == (None, "VALIDITY_FAILED")
    r = run(REGISTRY, "cleanup.decimate", 1, {"mesh": sphere(2)}, {"target_faces": 100},
            validate=validate_params, image_digest=DIGEST)  # fmt: skip
    assert (r.status, r.reason_code) == (OpStatus.FAILED, "VALIDITY_FAILED")
