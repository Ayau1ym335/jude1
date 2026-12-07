"""FN-KIO-04 Parse PLY, ASCII and binary (ALG-04; INT-03, FR-010, SEC-07).

Reads a PLY file into an indexed triangle mesh: ``float64[N, 3]`` vertices and ``int64[M, 3]``
triangles, both in file order, exactly as FN-KIO-03 does for OBJ. FN-KIO-05 then merges and
checks them like any other import. ASCII, binary little-endian and binary big-endian encodings
of the same object give identical arrays.

1. **Header** (ASCII, at most ``MAX_HEADER`` bytes): ``ply``, ``format ascii |
   binary_little_endian | binary_big_endian 1.0``, then ``comment`` / ``obj_info`` lines,
   ``element <name> <count>`` and its ``property <type> <name>`` or
   ``property list <count type> <item type> <name>`` lines, and ``end_header``. Types: char,
   uchar, short, ushort, int, uint, float, double and their int8 ... float64 aliases.
2. **Required:** element ``vertex`` with scalar x, y, z of type float or double; element
   ``face`` with the list property ``vertex_indices`` or ``vertex_index`` (count uchar, ushort
   or uint; index int or uint). Either missing is FILE_UNREADABLE, and so is a list property
   on the vertex element (no writer emits one; refusing keeps every encoding equal).
3. **Body**, element by element in declared order:
   - binary: scalar-only elements and all-triangle face lists are read with numpy dtypes of
     the declared endianness; other lists are walked record by record. Every count is checked
     against the bytes left before anything is read or allocated (truncated → FILE_UNREADABLE),
     and bytes after the last element are FILE_UNREADABLE too (as for binary STL);
   - ASCII: one non-blank line per element instance, with exactly the declared tokens.
     Numbers follow the STL grammar (float types) or are plain integers in the type's range.
   Unknown elements are skipped by their declared sizes or line counts.
4. **Polygons** k > 3 are triangulated exactly as FN-KIO-03 does (IDR-17): fan when strictly
   convex in the Newell plane, ear clipping otherwise, a counted fan fallback when not simple;
   k < 3 or k > ``MAX_POLYGON`` is FILE_UNREADABLE. Indices must name an existing vertex.
5. **Notices** (counts of ignored properties, and of elements): ``colors``, ``normals``,
   ``quality``, ``texture_coordinates``, ``other_vertex_properties``, ``face_properties``,
   ``other_elements``; and ``polygons_triangulated`` / ``polygons_fan`` /
   ``polygons_ear_clipped`` / ``polygons_not_simple``.

**Refusals** (``PlyParse.reason_code``): no faces → FILE_EMPTY; more than ``max_faces``
triangles → FACE_LIMIT (the face count is checked from the header, before the body is read); a
non-finite coordinate → NON_FINITE_COORDINATES; anything malformed → FILE_UNREADABLE.
``max_faces`` has no default (SEC-07).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
import re
import struct
from typing import Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k01_io.detect import FileFormat
from jude_kernel.k01_io.obj_parse import MAX_POLYGON, triangulate_face
from jude_kernel.k01_io.stl_parse import FACE_LIMIT, FILE_EMPTY, FILE_UNREADABLE, NON_FINITE

MAX_HEADER: Final = 65_536  # bytes (engineering limit, SEC-07): real headers are < 1 KiB
_NUMBER = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_INT = re.compile(rb"[+-]?\d+")
_NON_FINITE_WORDS: Final = {b"nan", b"inf", b"infinity"}
_END = re.compile(rb"^end_header[ \t]*\r?$", re.MULTILINE)

# PLY type -> numpy type code; struct letter; integer range (None for floats)
_TYPES: Final[Mapping[bytes, str]] = {
    b"char": "i1", b"int8": "i1", b"uchar": "u1", b"uint8": "u1",
    b"short": "i2", b"int16": "i2", b"ushort": "u2", b"uint16": "u2",
    b"int": "i4", b"int32": "i4", b"uint": "u4", b"uint32": "u4",
    b"float": "f4", b"float32": "f4", b"double": "f8", b"float64": "f8",
}  # fmt: skip
_STRUCT: Final = {"i1": "b", "u1": "B", "i2": "h", "u2": "H", "i4": "i", "u4": "I",
                  "f4": "f", "f8": "d"}  # fmt: skip
_FORMATS: Final = {
    b"ascii": None,
    b"binary_little_endian": "<",
    b"binary_big_endian": ">",
}
_FACE_LISTS: Final = (b"vertex_indices", b"vertex_index")
_COLORS: Final = {b"red", b"green", b"blue", b"alpha", b"r", b"g", b"b", b"a"}
_NORMALS: Final = {b"nx", b"ny", b"nz", b"normal_x", b"normal_y", b"normal_z"}
_QUALITY: Final = {b"quality", b"confidence", b"intensity"}
_TEXTURE: Final = {b"u", b"v", b"s", b"t", b"texture_u", b"texture_v", b"texture_s",
                   b"texture_t"}  # fmt: skip


@dataclass(frozen=True)
class PlyParse:
    """Vertices and triangles (read-only) on success, else ``reason_code`` and ``detail``.
    ``notices`` lists only non-zero counts, in name order."""

    vertices: NDArray[np.float64] | None
    faces: NDArray[np.int64] | None
    reason_code: str | None = None
    detail: str = ""
    notices: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class _Prop:
    name: bytes
    type: str  # numpy code of the value (list: of each item)
    count_type: str | None = None  # numpy code of the list length; None for a scalar


@dataclass
class _Element:
    name: bytes
    count: int
    props: list[_Prop] = field(default_factory=list)


class _RefusalError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def _unreadable(detail: str) -> _RefusalError:
    return _RefusalError(FILE_UNREADABLE, detail)


# --- header --------------------------------------------------------------------------------------


def _type(token: bytes, line: int) -> str:
    code = _TYPES.get(token)
    if code is None:
        raise _unreadable(f"header line {line}: unknown type {token[:20]!r}")
    return code


def _header(data: bytes) -> tuple[str | None, list[_Element], int]:
    """(endianness or None for ASCII, elements in order, offset of the body)."""
    end = _END.search(data, 0, MAX_HEADER)
    if end is None:
        raise _unreadable(f"no end_header within {MAX_HEADER} bytes")
    body = end.end() + 1 if data[end.end() : end.end() + 1] == b"\n" else end.end()
    lines = data[: end.start()].split(b"\n")
    if lines[0].rstrip(b"\r") != b"ply":
        raise _unreadable("header line 1: not a PLY file")
    fmt: bytes | None = None
    elements: list[_Element] = []
    for number, raw in enumerate(lines[1:], start=2):
        tokens = raw.rstrip(b"\r").split()
        if not tokens or tokens[0] in (b"comment", b"obj_info"):
            continue
        key = tokens[0]
        if key == b"format":
            if fmt is not None or len(tokens) != 3 or tokens[1] not in _FORMATS:
                raise _unreadable(f"header line {number}: bad format line")
            if tokens[2] != b"1.0":
                raise _unreadable(f"header line {number}: PLY version {tokens[2][:10]!r}")
            fmt = tokens[1]
        elif fmt is None:
            raise _unreadable(f"header line {number}: format line expected")
        elif key == b"element":
            if len(tokens) != 3 or not tokens[2].isdigit():
                raise _unreadable(f"header line {number}: bad element line")
            if any(e.name == tokens[1] for e in elements):
                raise _unreadable(f"header line {number}: element {tokens[1][:20]!r} twice")
            elements.append(_Element(tokens[1], int(tokens[2])))
        elif key == b"property":
            if not elements:
                raise _unreadable(f"header line {number}: property before any element")
            if len(tokens) == 5 and tokens[1] == b"list":
                prop = _Prop(tokens[4], _type(tokens[3], number), _type(tokens[2], number))
                if prop.count_type is not None and prop.count_type[0] == "f":
                    raise _unreadable(f"header line {number}: list count must be an integer")
            elif len(tokens) == 3:
                prop = _Prop(tokens[2], _type(tokens[1], number))
            else:
                raise _unreadable(f"header line {number}: bad property line")
            if any(p.name == prop.name for p in elements[-1].props):
                raise _unreadable(f"header line {number}: property {prop.name[:20]!r} twice")
            elements[-1].props.append(prop)
        else:
            raise _unreadable(f"header line {number}: unknown keyword {key[:20]!r}")
    if fmt is None:
        raise _unreadable("no format line")
    return _FORMATS[fmt], elements, body


def _required(elements: list[_Element]) -> tuple[_Element, _Element, bytes]:
    """The vertex and face elements and the face list's name, or FILE_UNREADABLE."""
    by_name = {e.name: e for e in elements}
    vertex, face = by_name.get(b"vertex"), by_name.get(b"face")
    if vertex is None:
        raise _unreadable("no vertex element")
    if any(p.count_type is not None for p in vertex.props):
        raise _unreadable("vertex element with a list property")
    props = {p.name: p for p in vertex.props}
    for axis in (b"x", b"y", b"z"):
        p = props.get(axis)
        if p is None or p.count_type is not None or p.type not in ("f4", "f8"):
            raise _unreadable(f"vertex property {axis.decode()} must be a float or double")
    if face is None:
        raise _unreadable("no face element")
    lists = [p for p in face.props if p.name in _FACE_LISTS and p.count_type is not None]
    if len(lists) != 1:
        raise _unreadable("face element needs one list property vertex_indices")
    if lists[0].count_type not in ("u1", "u2", "u4") or lists[0].type not in ("i4", "u4"):
        raise _unreadable("face list: count uchar/ushort/uint, index int/uint")
    return vertex, face, lists[0].name


def _notices(elements: list[_Element], face_list: bytes) -> dict[str, int]:
    out: dict[str, int] = {}

    def note(name: str) -> None:
        out[name] = out.get(name, 0) + 1

    for e in elements:
        if e.name == b"vertex":
            for p in e.props:
                n = p.name.lower()
                if n in (b"x", b"y", b"z"):
                    continue
                if n in _COLORS or n.startswith((b"diffuse_", b"ambient_", b"specular_")):
                    note("colors")
                elif n in _NORMALS:
                    note("normals")
                elif n in _QUALITY:
                    note("quality")
                elif n in _TEXTURE:
                    note("texture_coordinates")
                else:
                    note("other_vertex_properties")
        elif e.name == b"face":
            for p in e.props:
                if p.name != face_list:
                    note("face_properties")
        else:
            note("other_elements")
    return out


# --- binary body ---------------------------------------------------------------------------------


def _binary(
    data: bytes, offset: int, endian: str, elements: list[_Element], keep: dict[bytes, bytes]
) -> tuple[dict[bytes, NDArray[np.float64]], list[list[int]] | NDArray[np.int64]]:
    """Columns of the vertex element (``keep[b"vertex"]``: x, y, z) and the face lists."""
    coords: dict[bytes, NDArray[np.float64]] = {}
    faces: list[list[int]] | NDArray[np.int64] = []
    for e in elements:
        if not e.props:
            continue
        if all(p.count_type is None for p in e.props):  # fixed-size records: one dtype
            dtype = np.dtype([(p.name.decode("latin-1"), endian + p.type) for p in e.props])
            need = e.count * dtype.itemsize
            if offset + need > len(data):
                raise _unreadable(f"element {e.name[:20]!r}: truncated")
            if e.name == b"vertex":
                records = np.frombuffer(data, dtype, count=e.count, offset=offset)
                for axis in (b"x", b"y", b"z"):
                    coords[axis] = records[axis.decode()].astype(np.float64)
            offset += need
            continue
        if e.name == b"face" and len(e.props) == 1:  # the common case: all triangles
            fast = _triangles(data, offset, endian, e)
            if fast is not None:
                faces, offset = fast
                continue
        offset, lists = _walk(data, offset, endian, e, keep.get(e.name))
        if e.name == b"face":
            faces = lists
    if offset != len(data):
        raise _unreadable(f"{len(data) - offset} bytes after the last element")
    return coords, faces


def _triangles(
    data: bytes, offset: int, endian: str, e: _Element
) -> tuple[NDArray[np.int64], int] | None:
    """Every face a triangle: read them with one dtype; None when any face is not."""
    p = e.props[0]
    assert p.count_type is not None  # noqa: S101 - checked by _required
    dtype = np.dtype([("n", endian + p.count_type), ("i", endian + p.type, (3,))])
    need = e.count * dtype.itemsize
    if offset + need > len(data):
        return None  # maybe not all triangles; the walk reports a real truncation
    records = np.frombuffer(data, dtype, count=e.count, offset=offset)
    if not np.all(records["n"] == 3):
        return None
    return records["i"].astype(np.int64), offset + need


def _walk(
    data: bytes, offset: int, endian: str, e: _Element, keep: bytes | None
) -> tuple[int, list[list[int]]]:
    """Record by record: the lists named ``keep`` and the offset after the element."""
    kept: list[list[int]] = []
    size = len(data)
    for i in range(e.count):
        for p in e.props:
            if p.count_type is None:
                offset += np.dtype(p.type).itemsize
                if offset > size:
                    raise _unreadable(f"element {e.name[:20]!r}: truncated at record {i}")
                continue
            width = np.dtype(p.count_type).itemsize
            if offset + width > size:
                raise _unreadable(f"element {e.name[:20]!r}: truncated at record {i}")
            (k,) = struct.unpack_from(endian + _STRUCT[p.count_type], data, offset)
            offset += width
            if p.name == keep and not 3 <= k <= MAX_POLYGON:
                raise _unreadable(f"face {i}: {k} vertices")
            item = np.dtype(p.type).itemsize
            if offset + k * item > size:
                raise _unreadable(f"element {e.name[:20]!r}: truncated at record {i}")
            if p.name == keep:
                kept.append(list(struct.unpack_from(f"{endian}{k}{_STRUCT[p.type]}", data,
                                                    offset)))  # fmt: skip
            offset += k * item
    return offset, kept


# --- ASCII body ----------------------------------------------------------------------------------


def _ascii_value(token: bytes, code: str, line: int) -> float | int:
    if code[0] == "f":
        if token.lstrip(b"+-").lower() in _NON_FINITE_WORDS:
            raise _RefusalError(NON_FINITE, f"line {line}: non-finite value {token[:20]!r}")
        if not _NUMBER.fullmatch(token):
            raise _unreadable(f"line {line}: not a number {token[:20]!r}")
        return float(token)
    if not _INT.fullmatch(token):
        raise _unreadable(f"line {line}: not an integer {token[:20]!r}")
    value = int(token)
    info = np.iinfo(np.dtype(code))
    if not info.min <= value <= info.max:
        raise _unreadable(f"line {line}: {token[:20]!r} out of range for {code}")
    return value


def _ascii(
    data: bytes, offset: int, elements: list[_Element], face_list: bytes
) -> tuple[dict[bytes, NDArray[np.float64]], list[list[int]]]:
    header_lines = data[:offset].count(b"\n")
    rows = [(n, raw.split()) for n, raw in
            enumerate(data[offset:].split(b"\n"), start=header_lines + 1)]  # fmt: skip
    rows = [(n, tokens) for n, tokens in rows if tokens]
    at = 0
    coords: dict[bytes, NDArray[np.float64]] = {}
    faces: list[list[int]] = []
    for e in elements:
        if e.count > len(rows) - at:
            raise _unreadable(f"element {e.name[:20]!r}: {e.count} declared, data ends sooner")
        if e.name == b"vertex":
            xyz = np.empty((e.count, 3), np.float64)
        for r in range(e.count):
            line, tokens = rows[at + r]
            pos = 0
            for p in e.props:
                if pos >= len(tokens):
                    raise _unreadable(f"line {line}: too few values")
                if p.count_type is None:
                    value = _ascii_value(tokens[pos], p.type, line)
                    if e.name == b"vertex" and p.name in (b"x", b"y", b"z"):
                        xyz[r, b"xyz".index(p.name)] = value
                    pos += 1
                    continue
                k = int(_ascii_value(tokens[pos], p.count_type, line))
                items = tokens[pos + 1 : pos + 1 + k]
                if len(items) != k:
                    raise _unreadable(f"line {line}: list of {k} has {len(items)} values")
                values = [_ascii_value(t, p.type, line) for t in items]
                if e.name == b"face" and p.name == face_list:
                    if not 3 <= k <= MAX_POLYGON:
                        raise _unreadable(f"line {line}: face with {k} vertices")
                    faces.append([int(v) for v in values])
                pos += 1 + k
            if pos != len(tokens):
                raise _unreadable(f"line {line}: {len(tokens) - pos} values too many")
        if e.name == b"vertex":
            coords = {b"x": xyz[:, 0], b"y": xyz[:, 1], b"z": xyz[:, 2]}
        at += e.count
    if at != len(rows):
        raise _unreadable(f"line {rows[at][0]}: data after the last element")
    return coords, faces


# --- the parser ----------------------------------------------------------------------------------


def parse_ply(data: bytes, fmt: FileFormat, *, max_faces: int) -> PlyParse:
    """FN-KIO-04: vertices and triangles of a PLY file whose format FN-KIO-01 detected."""
    if isinstance(max_faces, bool) or not isinstance(max_faces, int) or max_faces < 1:
        raise KernelContractError("max_faces: the configured face cap is required (no default)")
    if fmt not in (FileFormat.PLY_ASCII, FileFormat.PLY_BIN_LE, FileFormat.PLY_BIN_BE):
        raise KernelContractError(f"parse_ply: not a PLY format: {fmt}")
    try:
        return _parse(data, fmt, max_faces)
    except _RefusalError as r:
        return PlyParse(None, None, r.code, r.detail)


def _parse(data: bytes, fmt: FileFormat, max_faces: int) -> PlyParse:
    endian, elements, body = _header(data)
    expected = {FileFormat.PLY_ASCII: None, FileFormat.PLY_BIN_LE: "<", FileFormat.PLY_BIN_BE: ">"}
    if endian != expected[fmt]:
        raise _unreadable("format line does not match the detected format")
    _, face, face_list = _required(elements)
    if face.count == 0:
        raise _RefusalError(FILE_EMPTY, "no faces")
    if face.count > max_faces:  # every face is at least one triangle
        raise _RefusalError(FACE_LIMIT, f"more than {max_faces} triangles")
    notices = _notices(elements, face_list)
    lists: list[list[int]] | NDArray[np.int64]
    if endian is None:
        coords, lists = _ascii(data, body, elements, face_list)
    else:
        coords, lists = _binary(data, body, endian, elements, {b"face": face_list})

    vertices = np.stack([coords[b"x"], coords[b"y"], coords[b"z"]], axis=1)
    if not np.all(np.isfinite(vertices)):
        row = int(np.argwhere(~np.isfinite(vertices))[0][0])
        raise _RefusalError(NON_FINITE, f"vertex {row}: non-finite coordinate")
    faces = _faces(vertices, lists, max_faces, notices)
    vertices.setflags(write=False)
    faces.setflags(write=False)
    return PlyParse(vertices, faces, notices=dict(sorted(notices.items())))


def _faces(
    vertices: NDArray[np.float64],
    lists: list[list[int]] | NDArray[np.int64],
    max_faces: int,
    notices: dict[str, int],
) -> NDArray[np.int64]:
    n = vertices.shape[0]
    if isinstance(lists, np.ndarray):  # all triangles, read in one piece
        bad = np.argwhere((lists < 0) | (lists >= n))
        if bad.size:
            raise _unreadable(f"face {int(bad[0][0])}: vertex index out of range")
        return lists
    total = sum(len(f) - 2 for f in lists)
    if total > max_faces:
        raise _RefusalError(FACE_LIMIT, f"more than {max_faces} triangles")
    out = np.empty((total, 3), np.int64)
    row = 0
    for i, refs in enumerate(lists):
        if min(refs) < 0 or max(refs) >= n:
            raise _unreadable(f"face {i}: vertex index out of range")
        idx = np.array(refs, np.int64)
        if idx.shape[0] == 3:
            out[row] = idx
            row += 1
            continue
        tris, rule = triangulate_face(vertices[idx])
        out[row : row + tris.shape[0]] = idx[tris]
        row += tris.shape[0]
        notices["polygons_triangulated"] = notices.get("polygons_triangulated", 0) + 1
        key = f"polygons_{rule}"
        notices[key] = notices.get(key, 0) + 1
    return out
