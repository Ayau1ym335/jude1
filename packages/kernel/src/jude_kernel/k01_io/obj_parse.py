"""FN-KIO-03 Parse OBJ, geometry only (ALG-03, ALG-25; INT-02, FR-010, SEC-07; IDR-17).

Reads a Wavefront OBJ file into an indexed triangle mesh: ``float64[N, 3]`` vertices (every
``v`` record, in file order) and ``int64[M, 3]`` triangles (in file order). FN-KIO-05 then
merges and checks them like any other import.

**Lines.** The file is read as bytes (UTF-8 or ASCII; a UTF-8 BOM is skipped), so names in
``o``/``g``/``mtllib`` records in any encoding never matter. ``#`` starts a comment anywhere on
a line; a line ending in ``\\`` continues on the next. Tokens are separated by spaces or tabs.

1. **Vertices** ``v x y z [w]``: x, y, z as float64 (plain decimal or scientific notation, as
   for STL). ``w`` is ignored; a w ≠ 1 is counted in the notices. ``v x y z r g b`` (vertex
   colours, written by some scanners) keeps x, y, z and counts the colours as ignored. Any
   other number of values is FILE_UNREADABLE.
2. **Faces** ``f a b c ...``, each reference ``v``, ``v/vt``, ``v/vt/vn`` or ``v//vn``. Vertex
   index i > 0 means vertex i - 1 (checked against all vertices at the end of the file);
   i < 0 means the vertex |i| before this line (relative, checked at once); 0 or out of range
   is FILE_UNREADABLE with the line. The vt and vn indices are checked for syntax only.
3. **Polygons** with k > 3 references are triangulated in their best-fit plane, the Newell
   normal n = Σ (y_i - y_{i+1})(z_i + z_{i+1}), ... (summed with ``math.fsum``), projected with
   ``plane_basis`` (ê₁ x ê₂ = n̂), so the polygon runs counter-clockwise in 2D. With exact
   ``orient2d`` on the projected doubles (IDR-17):
   - **convex** (simple, every turn strictly left): fan (0, i, i+1);
   - **simple but not convex**: ear clipping (ALG-25), which never inverts a triangle;
   - **not simple** (self-crossing, repeated vertex, collinear, zero Newell normal, or a
     coordinate outside the exact domain): fan, counted in ``polygons_not_simple``. The
     triangles are kept, as the FS says for degenerate polygons, and FN-KVL-02 reports them.
   Every triangle keeps the polygon's winding. k > ``MAX_POLYGON`` is FILE_UNREADABLE: the
   exact tests are O(k²), and no mesh writer emits such faces (SEC-07).
4. **Ignored with notices** (counts): vt, vn, materials (mtllib, usemtl, usemap, maplib),
   lines and points (l, p), free-form geometry (curv, surf, cstype, ...), groups and objects
   (o, g, s, mg), and display attributes. An unknown keyword is FILE_UNREADABLE.

**Refusals** (``ObjParse.reason_code``): no triangles → FILE_EMPTY; more than ``max_faces``
triangles → FACE_LIMIT (checked while reading); a non-finite coordinate →
NON_FINITE_COORDINATES; anything malformed → FILE_UNREADABLE. ``max_faces`` is the
deployment's face cap and has no default (SEC-07).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
import re
from typing import Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k01_io.stl_parse import (
    FACE_LIMIT,
    FILE_EMPTY,
    FILE_UNREADABLE,
    NON_FINITE,
)
from jude_kernel.shared.exact_order import dot3
from jude_kernel.shared.polygon import SIMPLE, _simple_polygon, plane_basis, triangulate_polygon
from jude_kernel.shared.predicates import OUT_OF_DOMAIN, orient2d_nb

MAX_POLYGON: Final = 1024  # references per face (engineering limit, SEC-07)
_NUMBER = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_INDEX = re.compile(rb"[+-]?\d+")
_NON_FINITE_WORDS: Final = {b"nan", b"inf", b"infinity"}
_BOM: Final = b"\xef\xbb\xbf"

# keyword -> notice name (ignored records; OBJ spec 3.0)
IGNORED: Final[Mapping[bytes, str]] = {
    b"vt": "texture_coordinates",
    b"vn": "normals",
    b"vp": "free_form",
    b"mtllib": "materials",
    b"usemtl": "materials",
    b"usemap": "materials",
    b"maplib": "materials",
    b"l": "lines",
    b"p": "points",
    b"o": "groups",
    b"g": "groups",
    b"s": "groups",
    b"mg": "groups",
    **{
        k: "free_form"
        for k in (
            b"cstype",
            b"deg",
            b"bmat",
            b"step",
            b"curv",
            b"curv2",
            b"surf",
            b"parm",
            b"trim",
            b"hole",
            b"scrv",
            b"sp",
            b"end",
            b"con",
        )
    },
    **{
        k: "display_attributes"
        for k in (
            b"bevel",
            b"c_interp",
            b"d_interp",
            b"lod",
            b"shadow_obj",
            b"trace_obj",
            b"ctech",
            b"stech",
            b"call",
            b"csh",
        )
    },
}


@dataclass(frozen=True)
class ObjParse:
    """Vertices and triangles (read-only) on success, else ``reason_code`` and ``detail``.

    ``notices`` counts what was read but not used (``texture_coordinates``, ``normals``,
    ``materials``, ...), ``w_not_one`` and ``vertex_colors``, and the polygons that were
    triangulated: ``polygons_triangulated`` = ``polygons_fan`` + ``polygons_ear_clipped`` +
    ``polygons_not_simple``. Only non-zero counts are listed, in name order.
    """

    vertices: NDArray[np.float64] | None
    faces: NDArray[np.int64] | None
    reason_code: str | None = None
    detail: str = ""
    notices: Mapping[str, int] = field(default_factory=dict)


class _RefusalError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def _number(token: bytes, line: int) -> float:
    if token.lstrip(b"+-").lower() in _NON_FINITE_WORDS:
        raise _RefusalError(NON_FINITE, f"line {line}: non-finite coordinate {token[:20]!r}")
    if not _NUMBER.fullmatch(token):
        raise _RefusalError(FILE_UNREADABLE, f"line {line}: not a number {token[:20]!r}")
    value = float(token)
    if not math.isfinite(value):  # e.g. 1e999 overflows to inf
        raise _RefusalError(NON_FINITE, f"line {line}: coordinate out of range {token[:20]!r}")
    return value


def _index(token: bytes, line: int) -> int:
    if not _INDEX.fullmatch(token):
        raise _RefusalError(FILE_UNREADABLE, f"line {line}: not an index {token[:20]!r}")
    value = int(token)
    if value == 0:
        raise _RefusalError(FILE_UNREADABLE, f"line {line}: index 0 (OBJ indices start at 1)")
    return value


def _vertex_ref(token: bytes, line: int, n_so_far: int) -> int:
    """The 0-based vertex of one face reference; positive ones are range-checked later."""
    parts = token.split(b"/")
    if len(parts) > 3 or parts[0] == b"" or (len(parts) == 2 and parts[1] == b""):
        raise _RefusalError(
            FILE_UNREADABLE, f"line {line}: malformed face reference {token[:20]!r}"
        )
    for extra in parts[1:]:
        if extra != b"":
            _index(extra, line)  # vt / vn: syntax only, the values are not used
    i = _index(parts[0], line)
    if i > 0:
        return i - 1
    if -i > n_so_far:
        raise _RefusalError(FILE_UNREADABLE, f"line {line}: relative index {i} before vertex 1")
    return n_so_far + i


def _lines(data: bytes) -> list[tuple[int, list[bytes]]]:
    """(first line number, tokens) per logical line: comments removed, continuations joined."""
    if data.startswith(_BOM):
        data = data[len(_BOM) :]
    out: list[tuple[int, list[bytes]]] = []
    pending: list[bytes] = []
    start = 0
    for number, raw in enumerate(data.split(b"\n"), start=1):
        text = raw.split(b"#", 1)[0].rstrip(b"\r \t")
        if not pending:
            start = number
        if text.endswith(b"\\"):
            pending.append(text[:-1])
            continue
        pending.append(text)
        tokens = b" ".join(pending).split()
        pending = []
        if tokens:
            out.append((start, tokens))
    if pending and b" ".join(pending).split():
        out.append((start, b" ".join(pending).split()))
    return out


def _newell(p: NDArray[np.float64]) -> NDArray[np.float64]:
    q = np.roll(p, -1, axis=0)
    terms = (
        (p[:, 1] - q[:, 1]) * (p[:, 2] + q[:, 2]),
        (p[:, 2] - q[:, 2]) * (p[:, 0] + q[:, 0]),
        (p[:, 0] - q[:, 0]) * (p[:, 1] + q[:, 1]),
    )
    return np.array([math.fsum(t.tolist()) for t in terms])


def _strictly_convex(x: NDArray[np.float64], y: NDArray[np.float64]) -> bool:
    """Every turn of the (simple) polygon is strictly left; a domain miss counts as not."""
    k = x.shape[0]
    for i in range(k):
        h, j = (i + k - 1) % k, (i + 1) % k
        o = orient2d_nb(x[h], y[h], x[i], y[i], x[j], y[j])
        if o == OUT_OF_DOMAIN or o <= 0:
            return False
    return True


def _fan(k: int) -> NDArray[np.int64]:
    i = np.arange(1, k - 1, dtype=np.int64)
    return np.stack([np.zeros_like(i), i, i + 1], axis=1)


def triangulate_face(points: NDArray[np.float64]) -> tuple[NDArray[np.int64], str]:
    """(k - 2 triangles over 0..k-1, rule) for one polygon: ``fan``, ``ear_clipped`` or
    ``not_simple`` (fan fallback). The triangles keep the polygon's winding."""
    k = points.shape[0]
    n = _newell(points)
    norm = math.sqrt(math.fsum(float(c) * float(c) for c in n))
    if norm == 0.0 or not math.isfinite(norm):
        return _fan(k), "not_simple"  # collinear or coincident points
    e1, e2 = plane_basis(n / norm)
    rel = points - points[0]
    x = np.ascontiguousarray(dot3(rel, e1))
    y = np.ascontiguousarray(dot3(rel, e2))
    if _simple_polygon(x, y) != SIMPLE:
        return _fan(k), "not_simple"
    if _strictly_convex(x, y):
        return _fan(k), "fan"
    try:
        return triangulate_polygon(x, y), "ear_clipped"
    except KernelContractError:  # a projected coordinate outside the exact domain
        return _fan(k), "not_simple"


def parse_obj(data: bytes, *, max_faces: int) -> ObjParse:
    """FN-KIO-03: vertices and triangles of an OBJ file (geometry only)."""
    if isinstance(max_faces, bool) or not isinstance(max_faces, int) or max_faces < 1:
        raise KernelContractError("max_faces: the configured face cap is required (no default)")
    try:
        return _parse(data, max_faces)
    except _RefusalError as r:
        return ObjParse(None, None, r.code, r.detail)


def _parse(data: bytes, max_faces: int) -> ObjParse:
    coords: list[float] = []
    polygons: list[tuple[int, list[int]]] = []  # (line, 0-based vertex indices)
    notices: dict[str, int] = {}
    n_triangles = 0

    def note(name: str, count: int = 1) -> None:
        notices[name] = notices.get(name, 0) + count

    for line, tokens in _lines(data):
        key, args = tokens[0], tokens[1:]
        if key == b"v":
            if len(args) not in (3, 4, 6):
                raise _RefusalError(FILE_UNREADABLE, f"line {line}: v needs x y z [w]")
            xyz = [_number(t, line) for t in args[:3]]
            if len(args) == 4 and _number(args[3], line) != 1.0:
                note("w_not_one")
            if len(args) == 6:
                for t in args[3:]:
                    _number(t, line)
                note("vertex_colors")
            coords.extend(xyz)
        elif key == b"f":
            k = len(args)
            if k < 3:
                raise _RefusalError(FILE_UNREADABLE, f"line {line}: a face needs 3 vertices")
            if k > MAX_POLYGON:
                raise _RefusalError(FILE_UNREADABLE, f"line {line}: face with {k} vertices")
            n_triangles += k - 2
            if n_triangles > max_faces:
                raise _RefusalError(FACE_LIMIT, f"more than {max_faces} triangles")
            n_so_far = len(coords) // 3
            polygons.append((line, [_vertex_ref(t, line, n_so_far) for t in args]))
        elif key in IGNORED:
            note(IGNORED[key])
        else:
            raise _RefusalError(FILE_UNREADABLE, f"line {line}: unknown keyword {key[:20]!r}")

    n_vertices = len(coords) // 3
    if not polygons:
        raise _RefusalError(FILE_EMPTY, "no faces")
    vertices = np.array(coords, dtype=np.float64).reshape(n_vertices, 3)
    faces = np.empty((n_triangles, 3), np.int64)
    row = 0
    for line, refs in polygons:
        if max(refs) >= n_vertices:
            raise _RefusalError(
                FILE_UNREADABLE, f"line {line}: vertex {max(refs) + 1} does not exist"
            )
        idx = np.array(refs, np.int64)
        if idx.shape[0] == 3:
            faces[row] = idx
            row += 1
            continue
        tris, rule = triangulate_face(vertices[idx])
        faces[row : row + tris.shape[0]] = idx[tris]
        row += tris.shape[0]
        note("polygons_triangulated")
        note(f"polygons_{rule}")
    vertices.setflags(write=False)
    faces.setflags(write=False)
    return ObjParse(vertices, faces, notices=dict(sorted(notices.items())))
