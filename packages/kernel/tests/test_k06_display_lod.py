"""UT-FN-KOP-04 / PT-FN-KOP-04: display LOD generation (ALG-17 family, ALG-56; TSK-KOP-04-K).

Completion criterion: the kernel's input validator rejects display_only artifacts (INV-10).
Also covered:
- the jude-mesh/1 (DS-14) round trip;
- the ALG-17 invariants: manifold in → manifold out, Euler characteristic kept, border kept;
- determinism, and the scalar carried by the nearest source vertex.
"""

from pathlib import Path
import struct

import numpy as np
import pytest

from jude_kernel.core import REGISTRY, Frame, KernelContractError, MeshArrays, run
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate import edge_topology
from jude_kernel.k03_frames import RigidTransform
from jude_kernel.k06_ops import decode_display_mesh, display_lod, encode_display_mesh
from jude_kernel.k08_replay import LoggedOp, mesh_geometry_sha256, replay, validate_params
from jude_kernel.shared.bvh import build_bvh

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
DIGEST = "sha256:" + "12" * 32


def load(rel: str, frame: Frame = Frame.F_ANAT) -> MeshArrays:
    data = (FIXTURES / rel / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return MeshArrays.create(mesh.V, mesh.F, frame=frame)


SPHERE = load("T1/icosphere_s4_r75")


# --- completion criterion: INV-10 ----------------------------------------------------------------


def test_completion_criterion_kernel_input_validator_rejects_display_only() -> None:
    lod = display_lod(SPHERE, target_faces=1000).mesh
    assert lod.display_only
    file_frame = MeshArrays.create(lod.V, lod.F, frame=Frame.F_FILE, display_only=True)
    with pytest.raises(KernelContractError, match="display_only"):  # IF-03 runner
        run(REGISTRY, "units.to_mm", 1, {"mesh": file_frame}, {"unit": "mm"},
            validate=validate_params, image_digest=DIGEST)  # fmt: skip


def test_completion_criterion_replay_refuses_a_display_only_cache_entry() -> None:
    original = MeshArrays.create(SPHERE.V, SPHERE.F, frame=Frame.F_FILE)
    sha = mesh_geometry_sha256(original)
    kw = dict(original_sha=sha, blobs={sha: original},
              unit_op=LoggedOp("units.to_mm", 1, {"unit": "mm"}), cleanup_ops=[],
              frame=RigidTransform.create(np.eye(4), from_frame=Frame.F_SCAN,
                                          to_frame=Frame.F_ANAT),
              design_ops=[], closure=None, image_digest=DIGEST)  # fmt: skip
    key = replay(REGISTRY, cache={}, **kw).steps[0].cache_key  # type: ignore[arg-type]
    assert key is not None
    lod = display_lod(MeshArrays.create(SPHERE.V, SPHERE.F, frame=Frame.F_SCAN), target_faces=500)
    with pytest.raises(KernelContractError, match="cache entry"):
        replay(REGISTRY, cache={key: lod.mesh}, **kw)  # type: ignore[arg-type]


def test_a_lod_cannot_be_decimated_again() -> None:
    lod = display_lod(SPHERE, target_faces=1000).mesh
    with pytest.raises(KernelContractError, match="INV-10"):
        display_lod(lod, target_faces=100)


# --- decimation ----------------------------------------------------------------------------------


@pytest.mark.parametrize(("rel", "chi"), [("T1/icosphere_s4_r75", 2), ("T1/torus_R60_r20", 0),
                                          ("T1/ellipsoid_asym_s4", 2)])  # fmt: skip
@pytest.mark.parametrize("target", [4000, 1000, 200])
def test_closed_phantoms_reach_the_budget_and_keep_topology(rel: str, chi: int,
                                                            target: int) -> None:  # fmt: skip
    src = load(rel)
    r = display_lod(src, target_faces=target)
    assert r.decimated and r.mesh.n_faces == target and r.source_faces == src.n_faces
    topo = edge_topology(r.mesh.V, r.mesh.F)
    assert (topo.euler_characteristic, topo.boundary_edges, topo.non_manifold_edges,
            topo.non_manifold_vertices) == (chi, 0, 0, 0)  # fmt: skip
    assert r.mesh.frame is src.frame and r.mesh.display_only


@pytest.mark.parametrize("cap", ["cap_planar_z-20", "cap_with_top_hole", "cap_wavy"])
def test_open_caps_keep_their_border(cap: str) -> None:  # ALG-17 boundary-edge lock
    src = load(f"T2/{cap}")
    before = edge_topology(src.V, src.F)
    r = display_lod(src, target_faces=src.n_faces // 5)
    after = edge_topology(r.mesh.V, r.mesh.F)
    assert len(after.loops) == len(before.loops)
    assert [lp.perimeter_mm for lp in after.loops] == [lp.perimeter_mm for lp in before.loops]
    assert after.euler_characteristic == before.euler_characteristic
    dev = np.sqrt(build_bvh(np.array(src.V), np.array(src.F)).closest_points(r.mesh.V).sqdist)
    assert float(dev.max()) < 1.0  # display LOD near the surface at 20 % of the faces


def test_planar_grid_stays_planar_with_its_corners() -> None:  # ALG-17 planar grid
    g = np.array([[x, y, 0.0] for y in range(11) for x in range(11)])
    f = [[y * 11 + x, y * 11 + x + 1, y * 11 + x + 12] for y in range(10) for x in range(10)]
    f += [[y * 11 + x, y * 11 + x + 12, y * 11 + x + 11] for y in range(10) for x in range(10)]
    mesh = MeshArrays.create(g, np.array(f), frame=Frame.F_ANAT)
    r = display_lod(mesh, target_faces=2)
    assert r.mesh.n_faces < mesh.n_faces and np.all(r.mesh.V[:, 2] == 0.0)
    for corner in ([0, 0], [10, 0], [0, 10], [10, 10]):  # the border is locked
        assert np.any(np.all(r.mesh.V[:, :2] == corner, axis=1))


def test_small_mesh_is_not_decimated() -> None:
    r = display_lod(SPHERE, target_faces=SPHERE.n_faces)
    assert not r.decimated and np.array_equal(r.mesh.V, SPHERE.V) and r.mesh.display_only


def test_deterministic() -> None:
    a, b = (display_lod(SPHERE, target_faces=700) for _ in range(2))
    assert np.array_equal(a.mesh.V, b.mesh.V) and np.array_equal(a.mesh.F, b.mesh.F)
    assert a.encode() == b.encode()


def test_scalar_comes_from_the_nearest_source_vertex() -> None:
    field = SPHERE.V[:, 2].copy()  # height as a stand-in scalar
    r = display_lod(SPHERE, target_faces=500, scalar=field)
    assert r.scalar is not None and r.scalar.shape == (r.mesh.n_vertices,)
    d = np.linalg.norm(r.mesh.V[:, None, :] - SPHERE.V[None, :, :], axis=2)
    nearest = np.argmin(d, axis=1)  # brute force; argmin takes the smallest id on a tie
    assert np.array_equal(r.scalar, field[nearest])


# --- jude-mesh/1 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("with_scalar", [False, True])
def test_jude_mesh_round_trip(with_scalar: bool) -> None:
    field = SPHERE.V[:, 0].copy() if with_scalar else None
    r = display_lod(SPHERE, target_faces=300, scalar=field)
    data = r.encode()
    assert data[:4] == b"JMSH" and struct.unpack_from("<HHII", data, 4) == (
        1,
        int(with_scalar),
        r.mesh.n_vertices,
        r.mesh.n_faces,
    )
    pos, faces, scalar = decode_display_mesh(data)
    assert np.array_equal(pos, r.mesh.V.astype(np.float32))
    assert np.array_equal(faces, r.mesh.F.astype(np.uint32))
    if with_scalar:
        assert r.scalar is not None and scalar is not None
        assert np.array_equal(scalar, r.scalar.astype(np.float32))
    else:
        assert scalar is None
    assert len(data) == 16 + 12 * r.mesh.n_vertices + 12 * r.mesh.n_faces + (
        4 * r.mesh.n_vertices if with_scalar else 0
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b[:10],
        lambda b: b"JMSX" + b[4:],
        lambda b: b[:4] + struct.pack("<H", 2) + b[6:],
        lambda b: b[:6] + struct.pack("<H", 4) + b[8:],
        lambda b: b + b"\x00",
    ],
)
def test_jude_mesh_refuses_malformed_payloads(mutate: object) -> None:
    data = encode_display_mesh(display_lod(SPHERE, target_faces=200).mesh)
    with pytest.raises(KernelContractError, match="jude-mesh"):
        decode_display_mesh(mutate(data))  # type: ignore[operator]


@pytest.mark.parametrize(
    "kw",
    [{"target_faces": 0}, {"target_faces": True}, {"target_faces": 10.0},
     {"target_faces": 100, "scalar": np.zeros(3)}],
)  # fmt: skip
def test_contract(kw: dict[str, object]) -> None:
    with pytest.raises(KernelContractError):
        display_lod(SPHERE, **kw)  # type: ignore[arg-type]


def test_encode_needs_a_scalar_per_vertex() -> None:
    with pytest.raises(KernelContractError, match="scalar"):
        encode_display_mesh(SPHERE, np.zeros(2))
