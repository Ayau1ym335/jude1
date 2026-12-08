"""UT-FN-KOP-01 / PT-FN-KOP-01: remove faces, ``cleanup.remove_faces`` (ALG-15, ALG-22, ALG-09;
TSK-KOP-01-K).

Completion criteria: re-application on the same input gives the identical geometry hash;
removed count = len(face_ids). ALG-15: remove one face, remove a component (FN-KVL-03 labels);
remaining face coordinates bit-identical. ALG-22: op-list replay equality, and disabling the op
gives back the original hash (shipped registry, FN-KRP-01). Errors: PARAM_INVALID,
OP_REJECTED_EMPTY.
"""

from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import Frame, MeshArrays
from jude_kernel.core.registry import REGISTRY
from jude_kernel.core.result import OpStatus
from jude_kernel.core.runner import run
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k02_validate.components import connected_components
from jude_kernel.k03_frames.transform import RigidTransform
from jude_kernel.k06_ops import remove_faces
from jude_kernel.k08_replay.geometry_hash import mesh_geometry_sha256
from jude_kernel.k08_replay.op_params import validate_params
from jude_kernel.k08_replay.replay import LoggedOp, replay

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
DIGEST = "sha256:" + "d" * 64
OP = "cleanup.remove_faces"
SHIFT = np.array([500.0, 0.0, 0.0])


def t1(name: str, frame: Frame = Frame.F_SCAN, **extra: Any) -> MeshArrays:
    data = (FIXTURES / "T1" / name / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    assert mesh is not None
    return MeshArrays.create(mesh.V, mesh.F, frame=frame, **extra)


def corners(mesh: MeshArrays) -> NDArray[np.float64]:
    out: NDArray[np.float64] = mesh.V[mesh.F]
    return out


def two_spheres() -> MeshArrays:
    """Two disjoint copies of the s4 icosphere: the second shifted by 500 mm, faces after."""
    a = t1("icosphere_s4_r75")
    n = a.n_vertices
    v = np.vstack([a.V, a.V + SHIFT])
    f = np.vstack([a.F, a.F + n])
    return MeshArrays.create(v, f, frame=Frame.F_SCAN)


# --- completion criteria -------------------------------------------------------------------------


def test_completion_criterion_reapplication_gives_the_identical_geometry_hash() -> None:
    mesh = t1("ellipsoid_asym_s4")
    ids = list(range(0, mesh.n_faces, 7))
    first = remove_faces(mesh, ids)
    again = remove_faces(mesh, ids)
    assert first.mesh is not None and again.mesh is not None
    assert mesh_geometry_sha256(first.mesh) == mesh_geometry_sha256(again.mesh)
    assert first.report == again.report


@settings(max_examples=60, deadline=None)
@given(st.sets(st.integers(0, 5119), min_size=1, max_size=600))
def test_completion_criterion_removed_count_and_remaining_faces_bit_identical(
    chosen: set[int],
) -> None:
    mesh = t1("icosphere_s4_r75")
    ids = sorted(chosen)
    out = remove_faces(mesh, ids)
    assert out.mesh is not None
    assert out.report["n_removed"] == len(ids) and out.report["removed_faces"] == ids
    keep = np.setdiff1d(np.arange(mesh.n_faces), ids)
    assert out.mesh.n_faces == mesh.n_faces - len(ids) == out.report["n_faces"]
    assert np.array_equal(corners(out.mesh), corners(mesh)[keep])  # bit-identical, same order
    used = np.unique(mesh.F[keep])
    assert np.array_equal(out.mesh.V, mesh.V[used])  # compacted, input order kept
    assert out.report["n_vertices_removed"] == mesh.n_vertices - used.size


# --- ALG-15 / ALG-09 -----------------------------------------------------------------------------


def test_remove_one_face() -> None:
    mesh = t1("icosphere_s4_r75")
    out = remove_faces(mesh, [17])
    assert out.mesh is not None and out.mesh.n_faces == mesh.n_faces - 1
    assert out.mesh.n_vertices == mesh.n_vertices  # its corners are used by neighbours
    assert out.report == {"removed_faces": [17], "n_removed": 1, "n_faces": mesh.n_faces - 1,
                          "n_vertices_removed": 0}  # fmt: skip


def test_remove_a_component_by_its_label() -> None:
    mesh = two_spheres()
    comps = connected_components(mesh.V, mesh.F)
    assert comps.components == 2  # ALG-09: two disjoint spheres
    second = np.flatnonzero(comps.labels == 1).tolist()
    out = remove_faces(mesh, second)
    assert out.mesh is not None
    one = t1("icosphere_s4_r75")
    assert mesh_geometry_sha256(out.mesh) in {mesh_geometry_sha256(one),
                                               mesh_geometry_sha256(MeshArrays.create(
                                                   one.V + SHIFT, one.F,
                                                   frame=Frame.F_SCAN))}  # fmt: skip
    assert out.report["n_vertices_removed"] == one.n_vertices


def test_tags_attributes_frame_and_flag_are_carried() -> None:
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [2, 2, 0]], np.float64)
    f = np.array([[0, 1, 2], [1, 3, 2], [3, 4, 2]])
    mesh = MeshArrays.create(v, f, frame=Frame.F_ANAT, face_tags=np.array([1, 2, 4]),
                             vertex_attrs={"w": np.arange(5.0)}, display_only=True)  # fmt: skip
    out = remove_faces(mesh, [2])
    assert out.mesh is not None
    assert out.mesh.F.tolist() == [[0, 1, 2], [1, 3, 2]] and out.mesh.n_vertices == 4
    assert out.mesh.face_tags is not None and out.mesh.face_tags.tolist() == [1, 2]
    assert out.mesh.vertex_attrs["w"].tolist() == [0.0, 1.0, 2.0, 3.0]
    assert (out.mesh.frame, out.mesh.display_only) == (Frame.F_ANAT, True)
    renumbered = remove_faces(mesh, [0])  # vertex 0 goes: the rest shift down, in order
    assert renumbered.mesh is not None and renumbered.mesh.F.tolist() == [[0, 2, 1], [2, 3, 1]]


# --- errors --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ids", "pointer", "problem"),
    [
        ([], "/face_ids", "empty"),
        ([3, 3], "/face_ids/1", "not strictly increasing"),
        ([5, 2], "/face_ids/1", "not strictly increasing"),
        ([0, 5120], "/face_ids/1", "out of range 0..5119"),
        ([-1], "/face_ids/0", "out of range 0..5119"),
        ([1.0], "/face_ids/0", "not an integer"),
        ([True], "/face_ids/0", "not an integer"),
    ],
)
def test_bad_face_ids_are_param_invalid(ids: list[Any], pointer: str, problem: str) -> None:
    out = remove_faces(t1("icosphere_s4_r75"), ids)
    assert (out.mesh, out.reason_code) == (None, "PARAM_INVALID")
    assert out.report == {"pointer": pointer, "problem": problem}


def test_removing_every_face_is_rejected_empty() -> None:
    mesh = t1("icosphere_s4_r75")
    out = remove_faces(mesh, list(range(mesh.n_faces)))
    assert (out.mesh, out.reason_code) == (None, "OP_REJECTED_EMPTY")


# --- registered op: runner and replay ------------------------------------------------------------


def run_op(mesh: MeshArrays, params: dict[str, Any]) -> Any:
    return run(REGISTRY, OP, 1, {"mesh": mesh}, params, validate=validate_params,
               image_digest=DIGEST)  # fmt: skip


def test_registered_op_through_the_runner() -> None:
    mesh = t1("torus_R60_r20")
    ok = run_op(mesh, {"face_ids": [1, 2, 3]})
    assert ok.status is OpStatus.OK and ok.report["n_removed"] == 3
    assert (run_op(mesh, {}).reason_code, run_op(mesh, {"face_ids": []}).reason_code) == (
        "PARAM_NOT_SET", "PARAM_INVALID")  # fmt: skip
    for bad in ({"face_ids": [2, 2]}, {"face_ids": [-1]}, {"face_ids": [1], "x": 1},
                {"face_ids": [10**6]}, {"face_ids": [3, 1]}):  # fmt: skip
        r = run_op(mesh, bad)
        assert (r.status, r.reason_code) == (OpStatus.REJECTED, "PARAM_INVALID"), bad
    empty = run_op(mesh, {"face_ids": list(range(mesh.n_faces))})
    assert (empty.status, empty.reason_code) == (OpStatus.REJECTED, "OP_REJECTED_EMPTY")
    assert dict(empty.outputs) == {}


FRAME = RigidTransform.create(np.eye(4), from_frame=Frame.F_SCAN, to_frame=Frame.F_ANAT)


def replayed(original: MeshArrays, cleanup: list[LoggedOp]) -> Any:
    sha = mesh_geometry_sha256(original)
    return replay(REGISTRY, original_sha=sha, blobs={sha: original},
                  unit_op=LoggedOp("units.to_mm", 1, {"unit": "mm"}), cleanup_ops=cleanup,
                  frame=FRAME, design_ops=[], closure=None, cache={},
                  image_digest=DIGEST)  # fmt: skip


def test_op_list_replay_is_equal_and_disabling_gives_the_original_hash() -> None:
    original = t1("ellipsoid_s4", frame=Frame.F_FILE)
    ops = [LoggedOp(OP, 1, {"face_ids": [0, 5, 9]}), LoggedOp(OP, 1, {"face_ids": [100, 101]})]
    a, b = replayed(original, ops), replayed(original, ops)
    assert a.status is OpStatus.OK and a.scan_prepared_sha == b.scan_prepared_sha
    direct = remove_faces(original, [0, 5, 9]).mesh
    assert direct is not None
    second = remove_faces(direct, [100, 101]).mesh
    assert second is not None and a.scan_prepared_sha == mesh_geometry_sha256(second)
    off = [LoggedOp(o.type, o.op_version, o.params, enabled=False) for o in ops]
    assert replayed(original, off).scan_prepared_sha == mesh_geometry_sha256(original)
