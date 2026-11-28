"""UT-FN-KIO-07 / PT-FN-KIO-07: re-read the exported file and compare (ALG-06; TSK-KIO-07-K).

Completion criterion: the corrupted-write injection test marks the export failed, and normal
exports pass with a max deviation ≤ 1e-4 mm.

The injection set is T10: the export of icosphere_s3_r75 by FN-KIO-06 plus corrupted copies.
Each fixture states which checks must fire (size, count, fidelity, sha256). The in-app model
is the same icosphere rebuilt in float64 by the fixture generator.
"""

import hashlib
import json
from pathlib import Path
import struct

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import Frame, KernelContractError, MeshArrays
from jude_kernel.core.tolerances import FILE_FIDELITY_MM
from jude_kernel.k01_io import compare_export, parse_stl, stl_header, write_binary_stl
from jude_kernel.k01_io.detect import FileFormat
from jude_kernel.k01_io.stl_reread import reread_corners

T10 = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "T10"
V, F = icosphere(3, 75.0)
MODEL = MeshArrays.create(V, F, frame=Frame.F_EXPORT)
OK = (T10 / "export_ok" / "export_ok.stl").read_bytes()
OK_SHA = hashlib.sha256(OK).hexdigest()
CASES = sorted(p.stem for p in T10.glob("*.json"))


def fired(name: str) -> dict[str, bool]:
    data = (T10 / name / f"{name}.stl").read_bytes()
    r = compare_export(data, MODEL, recorded_sha256=OK_SHA)
    return {
        "size": not r.size_ok,
        "count": not r.triangle_count_equal,
        "fidelity": r.within_tolerance is False,
        "sha256": not r.sha_equal,
    }


# --- completion criterion ------------------------------------------------------------------------


def test_t10_has_the_injection_cases() -> None:
    assert CASES == ["count_plus_one", "export_ok", "nan_coordinate", "triangles_swapped",
                     "truncated", "vertex_lsb_flip", "vertex_moved_0p5mm"]  # fmt: skip


@pytest.mark.parametrize("name", CASES)
def test_completion_criterion_each_injection_fires_exactly_its_checks(name: str) -> None:
    expected = json.loads((T10 / f"{name}.json").read_text())["checks_that_must_fire"]
    assert fired(name) == expected
    r = compare_export((T10 / name / f"{name}.stl").read_bytes(), MODEL, recorded_sha256=OK_SHA)
    assert r.passed is (name == "export_ok")  # every corrupted write marks the export failed
    assert (r.detail == "") is r.passed


def test_completion_criterion_normal_export_passes_within_file_fidelity() -> None:
    r = compare_export(OK, MODEL, recorded_sha256=OK_SHA)
    assert r.passed and r.max_vertex_deviation_mm is not None
    assert 0 < r.max_vertex_deviation_mm <= FILE_FIDELITY_MM
    assert r.max_vertex_deviation_mm <= 7.6e-6  # ALG-06 float32 bound for |x| <= 128 mm
    # the writer today produces the same bytes as the fixture
    assert write_binary_stl(MODEL, header=OK[:80].decode().rstrip()).data == OK


def test_as_json_matches_the_manifest_reimport_check() -> None:
    doc = compare_export(OK, MODEL, recorded_sha256=OK_SHA).as_json()
    assert set(doc) == {"passed", "triangle_count_equal", "max_vertex_deviation_mm",
                        "sha_equal", "tolerance_mm"}  # fmt: skip
    assert doc["tolerance_mm"] == 1e-4 and doc["passed"] is True


# --- ALG-06 invariants ---------------------------------------------------------------------------


def test_reversed_winding_fails() -> None:  # orientation preserved (ALG-06 invariant)
    flipped = MeshArrays.create(V, F[:, ::-1], frame=Frame.F_EXPORT)
    data = write_binary_stl(flipped, header="JUDE test").data
    r = compare_export(data, MODEL, recorded_sha256=hashlib.sha256(data).hexdigest())
    assert not r.passed and r.within_tolerance is False and r.triangle_count_equal


def test_mirrored_copy_fails() -> None:  # laterality preserved (VER-03)
    mirrored = MeshArrays.create(V * [1.0, -1.0, 1.0], F[:, ::-1], frame=Frame.F_EXPORT)
    data = write_binary_stl(mirrored, header="JUDE test").data
    r = compare_export(data, MODEL, recorded_sha256=hashlib.sha256(data).hexdigest())
    assert not r.passed and r.within_tolerance is False


def test_large_coordinates_report_their_rounding() -> None:  # ALG-06 edge: 1e4 mm
    far = MeshArrays.create(V + 1e4, F, frame=Frame.F_EXPORT)
    data = write_binary_stl(far, header="JUDE test").data
    r = compare_export(data, far, recorded_sha256=hashlib.sha256(data).hexdigest())
    assert r.max_vertex_deviation_mm is not None
    assert r.max_vertex_deviation_mm > 7.6e-6  # float32 spacing at 1e4 mm is ~1e-3 mm
    assert r.passed is (r.max_vertex_deviation_mm <= FILE_FIDELITY_MM)


def test_independent_reader_equals_the_import_parser() -> None:
    n, corners = reread_corners(OK)
    soup = parse_stl(OK, FileFormat.STL_BINARY, max_faces=10**6).soup
    assert n == F.shape[0] and corners is not None and soup is not None
    assert np.array_equal(corners.astype(np.float64).reshape(-1, 3), soup)


def test_reader_size_edges() -> None:
    assert reread_corners(b"short") == (-1, None)
    head = b"JUDE".ljust(80, b" ")
    n, corners = reread_corners(head + struct.pack("<I", 0))
    assert n == 0 and corners is not None and corners.shape == (0, 3, 3)


def test_empty_mesh_and_wrong_sha_record() -> None:
    empty = MeshArrays.create(np.zeros((0, 3)), np.zeros((0, 3), np.int32), frame=Frame.F_EXPORT)
    data = write_binary_stl(empty, header="JUDE test").data
    r = compare_export(data, empty, recorded_sha256=hashlib.sha256(data).hexdigest())
    assert r.passed and r.max_vertex_deviation_mm == 0.0
    wrong = compare_export(OK, MODEL, recorded_sha256="0" * 64)
    assert not wrong.passed and wrong.within_tolerance is True and "SHA-256" in wrong.detail


@pytest.mark.parametrize(
    "call",
    [
        lambda: compare_export("text", MODEL, recorded_sha256=OK_SHA),  # type: ignore[arg-type]
        lambda: compare_export(
            OK, MeshArrays.create(V, F, frame=Frame.F_ANAT), recorded_sha256=OK_SHA
        ),
        lambda: compare_export(
            OK,
            MeshArrays.create(V, F, frame=Frame.F_EXPORT, display_only=True),
            recorded_sha256=OK_SHA,
        ),
        lambda: compare_export(OK, MODEL, recorded_sha256="abc"),
    ],
)
def test_contract(call: object) -> None:
    with pytest.raises(KernelContractError):
        call()  # type: ignore[operator]


# --- properties ----------------------------------------------------------------------------------

coord = st.floats(-150.0, 150.0, allow_nan=False)


@settings(max_examples=100, deadline=None)
@given(st.lists(st.tuples(coord, coord, coord), min_size=3, max_size=60), st.data())
def test_property_round_trip_passes_and_any_byte_flip_fails(
    pts: list[tuple[float, ...]], data: st.DataObject
) -> None:
    v = np.array(pts, dtype=np.float64)
    m = len(pts) // 3
    f = np.arange(3 * m, dtype=np.int32).reshape(m, 3)
    mesh = MeshArrays.create(v, f, frame=Frame.F_EXPORT)
    written = write_binary_stl(mesh, header=stl_header("0.1.0", "J-0123ABCD", 1))
    ok = compare_export(written.data, mesh, recorded_sha256=written.sha256)
    assert ok.passed and ok.max_vertex_deviation_mm is not None
    assert ok.max_vertex_deviation_mm <= 1.6e-5  # half a float32 ulp per axis at 150 mm, x sqrt 3
    i = data.draw(st.integers(0, len(written.data) - 1))
    corrupt = bytearray(written.data)
    corrupt[i] ^= 1 << data.draw(st.integers(0, 7))
    assert not compare_export(bytes(corrupt), mesh, recorded_sha256=written.sha256).passed


def test_padded_file_fails_the_size_check() -> None:
    r = compare_export(OK + b"\x00", MODEL, recorded_sha256=OK_SHA)
    assert (r.passed, r.size_ok, r.within_tolerance) == (False, False, None)


def test_well_formed_file_with_another_count_fails_the_count_check() -> None:
    fewer = MeshArrays.create(V, F[:-1], frame=Frame.F_EXPORT)
    data = write_binary_stl(fewer, header="JUDE test").data
    r = compare_export(data, MODEL, recorded_sha256=hashlib.sha256(data).hexdigest())
    assert (r.passed, r.size_ok, r.triangle_count_equal, r.within_tolerance) == (
        False,
        True,
        False,
        None,
    )
    assert r.max_vertex_deviation_mm is None and "triangles" in r.detail
