"""UT-FN-KAN-02 / PT-FN-KAN-02: evaluate anchors on a mesh (ALG-33; TSK-KAN-02-K; SAF-08).

Completion criterion: an anchor evaluated after topology-preserving ops moves with the surface;
after a cleanup change it is refused (ANCHOR_TOPOLOGY_CHANGED). Also: the topology hash ignores
coordinates but sees face order and vertex count; on its own mesh an anchor evaluates to the
snapped point bit for bit (face, edge and vertex regions).
"""

import hashlib
from pathlib import Path
import struct
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k04_anchors import evaluate_on_mesh, snap_all, snap_to_surface, topology_sha256
from jude_kernel.k04_anchors.evaluate import ANCHOR_TOPOLOGY_CHANGED
from jude_kernel.shared.bvh import build_bvh

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
TRI_V = np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0], [0.0, 4.0, 0.0]])
TRI_F = np.array([[0, 1, 2]], np.int32)


def sphere() -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    data = (FIXTURES / "T1" / "icosphere_s4_r75" / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return mesh.V, mesh.F


def hints(n: int) -> NDArray[np.float64]:
    """Deterministic points around the sphere (golden-angle spiral, radius 90 mm)."""
    i = np.arange(n) + 0.5
    z = 1 - 2 * i / n
    r = np.sqrt(1 - z * z)
    phi = i * np.pi * (3 - np.sqrt(5))
    out: NDArray[np.float64] = 90.0 * np.stack([r * np.cos(phi), r * np.sin(phi), z], axis=1)
    return out


def anchors_on(v: NDArray[np.float64], f: NDArray[np.int32], n: int = 200) -> tuple[
    str, list[int], NDArray[np.float64], NDArray[np.float64]
]:  # fmt: skip
    found = snap_all(build_bvh(v, f), hints(n))
    return (topology_sha256(f, v.shape[0]), [a.face_id for a in found],
            np.array([a.bary for a in found]), np.array([a.xyz_mm for a in found]))  # fmt: skip


# --- completion criterion ------------------------------------------------------------------------


@settings(max_examples=25, deadline=None)
@given(
    st.floats(0.5, 2.0),
    st.tuples(*[st.floats(-50, 50)] * 3),
    st.floats(-5.0, 5.0),
)
def test_completion_criterion_anchors_move_with_the_surface(
    scale: float, shift: tuple[float, float, float], bulge: float
) -> None:
    v, f = sphere()
    ref, faces, bary, _ = anchors_on(v, f)
    # topology-preserving ops: scale, translate and a smooth radial bulge (same F, new V)
    radial = v / np.linalg.norm(v, axis=1)[:, None]
    moved = v * scale + np.array(shift) + bulge * radial * (v[:, 2:3] / 75.0)
    out = evaluate_on_mesh(moved, f, reference_topology_sha=ref, face=faces, bary=bary)
    assert out.reason_code is None and out.xyz_mm is not None
    a, b, c = moved[f[faces, 0]], moved[f[faces, 1]], moved[f[faces, 2]]
    assert np.array_equal(out.xyz_mm, bary[:, :1] * a + bary[:, 1:2] * b + bary[:, 2:] * c)
    again = snap_all(build_bvh(moved, f), out.xyz_mm)  # still on the moved surface
    assert max(x.snap_distance_mm for x in again) < 1e-6


def test_completion_criterion_a_cleanup_change_is_refused() -> None:
    v, f = sphere()
    ref, faces, bary, _ = anchors_on(v, f)
    removed = f[1:]  # one face gone: every later face_id now names another face
    out = evaluate_on_mesh(v, removed, reference_topology_sha=ref, face=[0], bary=[[1, 0, 0]])
    assert (out.xyz_mm, out.reason_code) == (None, ANCHOR_TOPOLOGY_CHANGED)
    assert out.reference_topology_sha == ref != out.target_topology_sha
    used = np.unique(f[: len(f) // 2])  # half removed and vertices compacted
    renumber = np.full(v.shape[0], -1)
    renumber[used] = np.arange(used.size)
    compact = renumber[f[: len(f) // 2]].astype(np.int32)
    out = evaluate_on_mesh(v[used], compact, reference_topology_sha=ref, face=faces[:1],
                           bary=bary[:1])  # fmt: skip
    assert out.reason_code == ANCHOR_TOPOLOGY_CHANGED


# --- topology hash -------------------------------------------------------------------------------


def test_topology_hash_ignores_coordinates_but_sees_order_and_counts() -> None:
    v, f = sphere()
    h = topology_sha256(f, v.shape[0])
    assert h == topology_sha256(f.astype(np.int64), v.shape[0])  # same values, same hash
    assert h != topology_sha256(f[::-1], v.shape[0])  # face order matters
    assert h != topology_sha256(f[:, [1, 2, 0]], v.shape[0])  # corner order (bary meaning)
    assert h != topology_sha256(f, v.shape[0] + 1)  # an extra vertex
    assert len(h) == 64 and h == h.lower()


def test_topology_hash_layout_is_the_documented_one() -> None:
    """The hash is stored with every landmark set (reference_topology_sha): its byte layout
    may never change, so it is recomputed here from the docstring's definition."""
    f = np.array([[0, 1, 2], [2, 1, 3]], np.int32)
    layout = b"JTOP1" + struct.pack("<QQ", 4, 2) + f.astype("<i4").tobytes(order="C")
    assert topology_sha256(f, 4) == hashlib.sha256(layout).hexdigest()


def test_face_permutation_is_refused() -> None:
    v, f = sphere()
    ref, faces, bary, _ = anchors_on(v, f, 5)
    out = evaluate_on_mesh(v, f[::-1].copy(), reference_topology_sha=ref, face=faces,
                           bary=bary)  # fmt: skip
    assert out.reason_code == ANCHOR_TOPOLOGY_CHANGED


# --- ALG-33 regions: evaluation on the own mesh is the snapped point ----------------------------


@pytest.mark.parametrize(
    "hint",
    [[1.0, 1.0, 3.0], [2.0, -3.0, 4.0], [-3.0, 2.0, 0.0], [3.0, 3.0, 0.0], [-1.0, -1.0, 0.0],
     [7.0, -4.0, 0.0], [0.0, 7.0, 4.0]],
)  # fmt: skip
def test_evaluation_reproduces_the_snap_in_every_region(hint: list[float]) -> None:
    a = snap_to_surface(build_bvh(TRI_V, TRI_F), hint)
    out = evaluate_on_mesh(TRI_V, TRI_F, reference_topology_sha=topology_sha256(TRI_F, 3),
                           face=[a.face_id], bary=[a.bary])  # fmt: skip
    assert out.xyz_mm is not None and tuple(out.xyz_mm[0]) == a.xyz_mm
    assert not out.xyz_mm.flags.writeable


def test_sphere_anchors_reproduce_their_snapped_points() -> None:
    v, f = sphere()
    ref, faces, bary, xyz = anchors_on(v, f)
    out = evaluate_on_mesh(v, f, reference_topology_sha=ref, face=faces, bary=bary)
    assert out.xyz_mm is not None and np.array_equal(out.xyz_mm, xyz)


# --- contract ------------------------------------------------------------------------------------


def test_contract_errors() -> None:
    ref = topology_sha256(TRI_F, 3)
    ok: dict[str, Any] = {"reference_topology_sha": ref, "face": [0], "bary": [[1.0, 0.0, 0.0]]}
    with pytest.raises(KernelContractError, match="64 lower-case hex"):
        evaluate_on_mesh(TRI_V, TRI_F, **{**ok, "reference_topology_sha": "abc"})
    with pytest.raises(KernelContractError, match="V: float64"):
        evaluate_on_mesh(TRI_V.astype(np.float32), TRI_F, **ok)
    with pytest.raises(KernelContractError, match="finite"):
        evaluate_on_mesh(np.full((3, 3), np.nan), TRI_F, **ok)
    with pytest.raises(KernelContractError, match="bary"):
        evaluate_on_mesh(TRI_V, TRI_F, **{**ok, "bary": [[np.inf, 0.0, 0.0]]})
    with pytest.raises(KernelContractError, match="out of range"):
        evaluate_on_mesh(TRI_V, TRI_F, **{**ok, "face": [1]})
    with pytest.raises(KernelContractError, match="index"):
        topology_sha256(TRI_F, 2)
    with pytest.raises(KernelContractError, match="integer"):
        topology_sha256(TRI_F.astype(np.float64), 3)
    with pytest.raises(KernelContractError, match="n_vertices"):
        topology_sha256(TRI_F, True)
