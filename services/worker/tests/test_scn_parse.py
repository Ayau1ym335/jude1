"""UT-FN-SCN-02: the ``scan.parse.v1`` handler (TSK-SCN-02-J; FR-010, FR-015, INT-01..03, INT-08,
SEC-07; ALG-01).

Completion criterion: reference files of each format import with V/F equal to a reference
parser (the T4 format set imports to ``expected_sphere.jarr``, STL after the exact weld);
corrupt, empty and oversize files give distinct reasons. Detection is independent of the file
name: the handler never sees one.
"""

import hashlib
from pathlib import Path
import struct
from typing import Any

import numpy as np
import pytest

from jude_kernel.core import OpStatus, decode_mesh
from jude_kernel.k01_io import FileFormat, detect_bytes
from jude_worker.jobs.blob_io import INPUT_BLOBS
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.scn import OUTPUT, SCAN_PARSE, parse_handler

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
T4 = FIXTURES / "T4" / "format_set"
DIGEST = "sha256:" + "a" * 64
CAP = 1_000_000
REFERENCE = decode_mesh((T4 / "expected_sphere.jarr").read_bytes())


def run(data: bytes, max_faces: Any = CAP) -> Any:
    sha = hashlib.sha256(data).hexdigest()
    payload = {"inputs": [sha], INPUT_BLOBS: {sha: data}, "params": {"scan_id": "s",
               "max_faces": max_faces}}  # fmt: skip
    return parse_handler(DIGEST)(payload)


@pytest.mark.parametrize(
    "name",
    ["sphere_binary.stl", "sphere_ascii.stl", "sphere.obj", "sphere_negative_indices.obj",
     "sphere_texture_refs.obj", "sphere_ascii.ply", "sphere_le.ply", "sphere_be.ply"],
)  # fmt: skip
def test_completion_criterion_each_format_imports_to_the_reference(name: str) -> None:
    data = (T4 / name).read_bytes()
    r = run(data)
    assert r.status is OpStatus.OK, r.reason_code
    mesh = r.outputs[OUTPUT]
    assert (mesh.n_vertices, mesh.n_faces) == (REFERENCE.n_vertices, REFERENCE.n_faces)
    assert np.array_equal(mesh.V[mesh.F], REFERENCE.V[REFERENCE.F])  # the same corners
    assert mesh.frame.value == "F_file"
    detected = detect_bytes(data).format
    assert detected is not None and r.report["format"] == detected.value
    assert (r.report["n_vertices"], r.report["n_faces"]) == (162, 320)


def test_quads_and_ignored_attributes_are_reported() -> None:
    quads = run((T4 / "cube_quads.obj").read_bytes())
    assert quads.status is OpStatus.OK and quads.report["polygons_triangulated"] == 6
    assert quads.outputs[OUTPUT].n_faces == 12
    textured = run((T4 / "sphere_texture_refs.obj").read_bytes())
    assert textured.report["ignored"]["texture_coordinates"] > 0
    assert any(n.startswith("texture_coordinates=") for n in textured.report["notices"])


def binary_stl(facets: list[list[list[float]]]) -> bytes:
    out = b"\0" * 80 + struct.pack("<I", len(facets))
    for tri in facets:
        out += struct.pack("<12fH", 0, 0, 0, *[c for v in tri for c in v], 0)
    return out


@pytest.mark.parametrize(
    ("data", "cap", "reason"),
    [
        (b"", CAP, "FILE_UNREADABLE"),  # nothing to detect
        (bytes(range(256)) * 7, CAP, "FILE_UNREADABLE"),  # random bytes
        (binary_stl([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]])[:-10], CAP, "FILE_UNREADABLE"),
        (b"solid x\nendsolid x\n", CAP, "FILE_UNREADABLE"),  # not detectable as STL
        (b"ply\nformat ascii 1.0\nelement vertex 0\nproperty float x\nproperty float y\n"
         b"property float z\nelement face 0\nproperty list uchar int vertex_indices\nend_header\n",
         CAP, "FILE_EMPTY"),
        ((T4 / "sphere_binary.stl").read_bytes(), 100, "FACE_LIMIT"),
        (binary_stl([[[0, 0, 0], [float("nan"), 0, 0], [0, 1, 0]]]), CAP,
         "NON_FINITE_COORDINATES"),
    ],
)  # fmt: skip
def test_completion_criterion_bad_files_give_distinct_reasons(
    data: bytes, cap: int, reason: str
) -> None:
    r = run(data, cap)
    assert (r.status, r.reason_code) == (OpStatus.REJECTED, reason)
    assert dict(r.outputs) == {}


def test_detection_does_not_depend_on_any_name() -> None:
    """The same bytes give the same result whatever the upload was called: no name is passed."""
    data = (T4 / "sphere_le.ply").read_bytes()
    assert detect_bytes(data).format is FileFormat.PLY_BIN_LE
    assert run(data).report == run(data).report


@pytest.mark.parametrize("cap", [None, 0, True, "1000"])
def test_the_face_cap_must_be_given(cap: Any) -> None:
    r = run((T4 / "sphere.obj").read_bytes(), cap)
    assert (r.status, r.reason_code) == (OpStatus.REJECTED, "PARAM_NOT_SET")


def test_the_handler_is_registered_in_every_environment() -> None:
    assert SCAN_PARSE in make_handlers(DIGEST)
    assert SCAN_PARSE in make_handlers(DIGEST, test_only_jobs=True)
