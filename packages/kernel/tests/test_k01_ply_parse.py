"""UT-FN-KIO-04 / PT-FN-KIO-04: parse PLY, ASCII and binary (ALG-04; TSK-KIO-04-K).

Completion criterion: ASCII, binary LE and binary BE encodings of the same object give identical
arrays. Invariant: the same V/F as the STL import of the same object after welding: the T4
format set says every sphere_* file imports to expected_sphere.jarr. Objects with extra
properties, extra elements, polygons and every count/index type are written by an independent
``struct`` writer below, in all three encodings.
"""

from dataclasses import dataclass, field
from pathlib import Path
import struct

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
import pytest

from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k01_io import FileFormat, PlyParse, detect_bytes, parse_ply
from jude_kernel.k01_io.obj_parse import MAX_POLYGON

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
T4 = FIXTURES / "T4" / "format_set"
CAP = 1_000_000
ENCODINGS = {"ascii": FileFormat.PLY_ASCII, "binary_little_endian": FileFormat.PLY_BIN_LE,
             "binary_big_endian": FileFormat.PLY_BIN_BE}  # fmt: skip
LETTER = {"char": "b", "uchar": "B", "short": "h", "ushort": "H", "int": "i", "uint": "I",
          "float": "f", "double": "d"}  # fmt: skip


@dataclass
class Ply:
    """A PLY object: element name -> (property declarations, rows of values)."""

    xyz_type: str = "double"
    vertices: list[tuple[float, float, float]] = field(default_factory=list)
    extra_vertex: list[tuple[str, str]] = field(default_factory=list)  # (type, name)
    faces: list[list[int]] = field(default_factory=list)
    count_type: str = "uchar"
    index_type: str = "int"
    extra_face: list[tuple[str, str]] = field(default_factory=list)
    edges: int = 0  # an extra element "edge" with two ints and a list
    face_name: str = "vertex_indices"

    def write(self, fmt: str) -> bytes:
        head = ["ply", f"format {fmt} 1.0", "comment synthetic"]
        head.append(f"element vertex {len(self.vertices)}")
        head += [f"property {self.xyz_type} {a}" for a in "xyz"]
        head += [f"property {t} {n}" for t, n in self.extra_vertex]
        if self.edges:
            head += [f"element edge {self.edges}", "property int vertex1", "property int vertex2",
                     "property list uchar short tags"]  # fmt: skip
        head.append(f"element face {len(self.faces)}")
        head.append(f"property list {self.count_type} {self.index_type} {self.face_name}")
        head += [f"property {t} {n}" for t, n in self.extra_face]
        head.append("end_header")
        out = ("\n".join(head) + "\n").encode()
        vrows = [(list(v), [(t, 1) for t, _ in self.extra_vertex]) for v in self.vertices]
        erows: list[tuple[int, int, list[int]]] = [
            (i % 3, (i + 1) % 3, [7, -2]) for i in range(self.edges)
        ]
        if fmt == "ascii":
            lines = [" ".join([repr(c) for c in v] + [str(x) for _, x in extra])
                     for v, extra in vrows]  # fmt: skip
            lines += [f"{a} {b} {len(t)} " + " ".join(map(str, t)) for a, b, t in erows]
            lines += [" ".join(map(str, [len(f), *f] + [3] * len(self.extra_face)))
                      for f in self.faces]  # fmt: skip
            return out + ("\n".join(lines) + "\n").encode()
        e = "<" if fmt == "binary_little_endian" else ">"
        body = b""
        xyz = LETTER[self.xyz_type] * 3
        for v, extra in vrows:
            body += struct.pack(e + xyz, *v)
            body += b"".join(struct.pack(e + LETTER[t], x) for t, x in extra)
        for a, b, t in erows:
            body += struct.pack(e + "iiB", a, b, len(t)) + struct.pack(f"{e}{len(t)}h", *t)
        for f in self.faces:
            body += struct.pack(e + LETTER[self.count_type], len(f))
            body += struct.pack(f"{e}{len(f)}{LETTER[self.index_type]}", *f)
            body += b"".join(struct.pack(e + LETTER[t], 3) for t, _ in self.extra_face)
        return out + body


def parse(data: bytes, cap: int = CAP) -> PlyParse:
    fmt = detect_bytes(data).format
    if fmt not in ENCODINGS.values():  # a header FN-KIO-01 already rejects: read it as ASCII
        fmt = FileFormat.PLY_ASCII
    return parse_ply(data, fmt, max_faces=cap)  # type: ignore[arg-type]


def ok(data: bytes, cap: int = CAP) -> PlyParse:
    p = parse(data, cap)
    assert p.reason_code is None, p.detail
    return p


def refused(data: bytes, cap: int = CAP) -> tuple[str | None, str]:
    p = parse(data, cap)
    assert p.vertices is None and p.faces is None
    return p.reason_code, p.detail


def all_three(obj: Ply) -> list[PlyParse]:
    return [ok(obj.write(fmt)) for fmt in ENCODINGS]


def identical(results: list[PlyParse]) -> None:
    first = results[0]
    assert first.vertices is not None and first.faces is not None
    for r in results[1:]:
        assert r.vertices is not None and r.faces is not None
        assert r.vertices.tobytes() == first.vertices.tobytes()
        assert r.faces.tobytes() == first.faces.tobytes()
        assert r.notices == first.notices


SQUARE = Ply(
    vertices=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0), (0.5, 0.5, 1.0)],
    faces=[[0, 3, 2, 1], [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]],
)


# --- completion criterion ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["sphere_ascii.ply", "sphere_le.ply", "sphere_be.ply"])
def test_completion_criterion_t4_ply_files_give_the_reference_v_and_f(name: str) -> None:
    reference = decode_mesh((T4 / "expected_sphere.jarr").read_bytes())
    p = ok((T4 / name).read_bytes())
    assert p.vertices is not None and p.faces is not None
    assert np.array_equal(p.vertices, reference.V) and np.array_equal(p.faces, reference.F)
    assert not p.vertices.flags.writeable and not p.faces.flags.writeable


def test_completion_criterion_three_encodings_give_identical_arrays() -> None:
    results = [ok((T4 / n).read_bytes()) for n in ("sphere_ascii.ply", "sphere_le.ply",
                                                    "sphere_be.ply")]  # fmt: skip
    identical(results)
    rich = Ply(xyz_type="float", vertices=SQUARE.vertices, faces=SQUARE.faces,
               extra_vertex=[("uchar", "red"), ("uchar", "green"), ("uchar", "blue"),
                             ("float", "nx"), ("float", "ny"), ("float", "nz"),
                             ("float", "quality"), ("float", "u"), ("int", "label")],
               extra_face=[("uchar", "flags"), ("float", "weight")], edges=2,
               count_type="ushort", index_type="uint")  # fmt: skip
    results = all_three(rich)
    identical(results)
    assert results[0].notices == {
        "colors": 3, "face_properties": 2, "normals": 3, "other_elements": 1,
        "other_vertex_properties": 1, "polygons_fan": 1, "polygons_triangulated": 1,
        "quality": 1, "texture_coordinates": 1,
    }  # fmt: skip


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.tuples(*[st.integers(-1000, 1000).map(lambda i: i / 8)] * 3), min_size=4, max_size=12
    ),
    st.data(),
    st.sampled_from(["float", "double"]),
    st.sampled_from(["uchar", "ushort", "uint"]),
    st.sampled_from(["int", "uint"]),
    st.integers(0, 3),
)
def test_any_object_reads_the_same_in_every_encoding(
    vertices: list[tuple[float, float, float]],
    data: st.DataObject,
    xyz_type: str,
    count_type: str,
    index_type: str,
    edges: int,
) -> None:
    n = len(vertices)
    faces = data.draw(st.lists(st.lists(st.integers(0, n - 1), min_size=3, max_size=6),
                               min_size=1, max_size=8))  # fmt: skip
    obj = Ply(xyz_type=xyz_type, vertices=vertices, faces=faces, count_type=count_type,
              index_type=index_type, edges=edges, extra_vertex=[("uchar", "alpha")])  # fmt: skip
    results = all_three(obj)
    identical(results)
    p = results[0]
    assert p.vertices is not None and p.faces is not None
    assert p.vertices.tolist() == [list(v) for v in vertices]  # k/8 is exact in float32
    assert p.faces.shape[0] == sum(len(f) - 2 for f in faces)


# --- polygons, names -----------------------------------------------------------------------------


def test_polygons_are_triangulated_as_for_obj() -> None:
    p = ok(SQUARE.write("ascii"))
    assert p.faces is not None and p.faces.shape == (6, 3)
    assert p.faces[:2].tolist() == [[0, 3, 2], [0, 2, 1]]  # convex quad: fan, winding kept
    concave = Ply(vertices=[(0, 0, 0), (4, 0, 0), (1, 1, 0), (0, 4, 0)], faces=[[0, 1, 2, 3]])
    p = ok(concave.write("binary_little_endian"))
    assert dict(p.notices) == {"polygons_ear_clipped": 1, "polygons_triangulated": 1}


def test_vertex_index_is_an_accepted_face_list_name() -> None:
    obj = Ply(vertices=SQUARE.vertices, faces=SQUARE.faces, face_name="vertex_index")
    identical([ok(SQUARE.write("ascii")), ok(obj.write("ascii"))])


def test_vertex_element_may_follow_the_faces() -> None:
    text = ("ply\nformat ascii 1.0\nelement face 1\nproperty list uchar int vertex_indices\n"
            "element vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
            "end_header\n3 0 1 2\n0 0 0\n1 0 0\n0 1 0\n")  # fmt: skip
    p = ok(text.encode())
    assert p.faces is not None and p.faces.tolist() == [[0, 1, 2]]


def test_crlf_header_and_blank_ascii_lines() -> None:
    text = SQUARE.write("ascii").decode().replace("\n", "\r\n")
    text = text.replace("end_header\r\n", "end_header\r\n\r\n")
    identical([ok(text.encode()), ok(SQUARE.write("ascii"))])


# --- refusals (FILE_UNREADABLE and the other codes) ----------------------------------------------

HEAD = "ply\nformat ascii 1.0\n"
VERT = "element vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
FACE = "element face 1\nproperty list uchar int vertex_indices\n"
BODY = "0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n"


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ("ply\nformat ascii 1.0\n" + VERT + FACE, "no end_header"),
        ("plyx\nformat ascii 1.0\nend_header\n", "not a PLY file"),
        ("ply\nformat ascii 2.0\nend_header\n", "PLY version"),
        ("ply\nelement vertex 1\nend_header\n", "format line expected"),
        (HEAD + "property float x\nend_header\n", "property before any element"),
        (HEAD + VERT + "property float x\n" + FACE + "end_header\n", "property b'x' twice"),
        (HEAD + VERT + VERT + "end_header\n", "element b'vertex' twice"),
        (HEAD + "element vertex 1\nproperty half x\nend_header\n", "unknown type"),
        (HEAD + "element vertex -1\nend_header\n", "bad element line"),
        (HEAD + "texture x\nend_header\n", "unknown keyword"),
        (HEAD + FACE + "end_header\n3 0 1 2\n", "no vertex element"),
        (HEAD + VERT.replace("float z", "int z") + FACE + "end_header\n" + BODY, "z must be"),
        (HEAD + VERT + "end_header\n0 0 0\n1 0 0\n0 1 0\n", "no face element"),
        (
            HEAD + VERT + "element face 1\nproperty list uchar int corners\nend_header\n" + BODY,
            "vertex_indices",
        ),
        (
            HEAD + VERT + "element face 1\nproperty list float int vertex_indices\nend_header\n",
            "list count must be an integer",
        ),
        (
            HEAD + VERT + "element face 1\nproperty list uchar float vertex_indices\nend_header\n",
            "index int/uint",
        ),
        (
            HEAD + VERT + "property list uchar int extra\n" + FACE + "end_header\n",
            "vertex element with a list property",
        ),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n", "data ends sooner"),
        (HEAD + VERT + FACE + "end_header\n0 0\n1 0 0\n0 1 0\n3 0 1 2\n", "too few values"),
        (HEAD + VERT + FACE + "end_header\n0 0 0 9\n1 0 0\n0 1 0\n3 0 1 2\n", "values too many"),
        (HEAD + VERT + FACE + "end_header\n" + BODY + "1 2 3\n", "data after the last element"),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n0 1 0\n4 0 1 2\n", "list of 4 has 3"),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n0 1 0\n2 0 1\n", "face with 2"),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 3\n", "out of range"),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 -1\n", "out of range"),
        (HEAD + VERT + FACE + "end_header\n0,5 0 0\n1 0 0\n0 1 0\n3 0 1 2\n", "not a number"),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2.0\n", "not an integer"),
        (HEAD + VERT + FACE + "end_header\n0 0 0\n1 0 0\n0 1 0\n256 0 1 2\n", "out of range"),
    ],
)
def test_malformed_ascii_is_file_unreadable(text: str, detail: str) -> None:
    code, got = refused(text.encode())
    assert code == "FILE_UNREADABLE" and detail in got, got


@pytest.mark.parametrize("fmt", ["binary_little_endian", "binary_big_endian"])
def test_truncated_or_padded_binary_is_file_unreadable(fmt: str) -> None:
    data = SQUARE.write(fmt)
    assert ok(data).faces is not None
    for cut in (1, 4, 30, len(data) - data.index(b"end_header\n") - 12):
        code, detail = refused(data[:-cut])
        assert code == "FILE_UNREADABLE" and "truncated" in detail, (cut, detail)
    assert refused(data + b"\x00") == ("FILE_UNREADABLE", "1 bytes after the last element")


@pytest.mark.parametrize("fmt", ["binary_little_endian", "binary_big_endian"])
def test_binary_index_out_of_range_and_bad_counts(fmt: str) -> None:
    bad = Ply(vertices=SQUARE.vertices, faces=[[0, 1, 5]])
    assert refused(bad.write(fmt))[1] == "face 0: vertex index out of range"
    neg = Ply(vertices=SQUARE.vertices, faces=[[0, 1, 2, -1]])
    assert "out of range" in refused(neg.write(fmt))[1]
    two = Ply(vertices=SQUARE.vertices, faces=[[0, 1]])
    assert refused(two.write(fmt))[1] == "face 0: 2 vertices"


def test_huge_polygons_are_refused() -> None:
    k = MAX_POLYGON + 1
    obj = Ply(vertices=[(float(i), float(i * i), 0.0) for i in range(k)], faces=[list(range(k))],
              count_type="ushort")  # fmt: skip
    for fmt in ENCODINGS:
        code, detail = refused(obj.write(fmt))
        assert code == "FILE_UNREADABLE" and f"{k} vertices" in detail


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
@pytest.mark.parametrize("fmt", list(ENCODINGS))
def test_non_finite_coordinates_are_refused(bad: float, fmt: str) -> None:
    obj = Ply(vertices=[(0.0, 0.0, 0.0), (1.0, bad, 0.0), (0.0, 1.0, 0.0)], faces=[[0, 1, 2]])
    data = obj.write(fmt).replace(b"nan", b"NaN") if fmt == "ascii" else obj.write(fmt)
    assert refused(data)[0] == "NON_FINITE_COORDINATES"


@pytest.mark.parametrize("fmt", list(ENCODINGS))
def test_no_faces_is_empty(fmt: str) -> None:
    obj = Ply(vertices=SQUARE.vertices, faces=[])
    assert refused(obj.write(fmt)) == ("FILE_EMPTY", "no faces")


@pytest.mark.parametrize("fmt", list(ENCODINGS))
def test_face_cap_from_the_header_and_after_splitting(fmt: str) -> None:
    data = SQUARE.write(fmt)  # 5 faces -> 6 triangles
    assert ok(data, cap=6).faces is not None
    assert refused(data, cap=5) == ("FACE_LIMIT", "more than 5 triangles")
    assert refused(data, cap=4) == ("FACE_LIMIT", "more than 4 triangles")  # from the header


def test_huge_declared_counts_allocate_nothing() -> None:
    head = ("ply\nformat binary_little_endian 1.0\nelement vertex 4000000000\n"
            "property double x\nproperty double y\nproperty double z\nelement face 1\n"
            "property list uchar int vertex_indices\nend_header\n")  # fmt: skip
    code, detail = refused(head.encode() + b"\x00" * 64)
    assert code == "FILE_UNREADABLE" and "truncated" in detail


def test_the_detected_format_must_match_the_header() -> None:
    data = SQUARE.write("binary_little_endian")
    p = parse_ply(data, FileFormat.PLY_BIN_BE, max_faces=CAP)
    assert (p.reason_code, p.detail) == (
        "FILE_UNREADABLE", "format line does not match the detected format")  # fmt: skip


@pytest.mark.parametrize("cap", [0, -1, True, 1.5, None])
def test_the_face_cap_has_no_default(cap: object) -> None:
    with pytest.raises(KernelContractError, match="max_faces"):
        parse_ply(b"", FileFormat.PLY_ASCII, max_faces=cap)  # type: ignore[arg-type]


def test_only_ply_formats_are_accepted() -> None:
    with pytest.raises(KernelContractError, match="not a PLY format"):
        parse_ply(b"", FileFormat.OBJ, max_faces=CAP)
