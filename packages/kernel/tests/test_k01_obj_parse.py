"""UT-FN-KIO-03 / PT-FN-KIO-03: parse OBJ, geometry only (ALG-03, ALG-25; TSK-KIO-03-K;
IDR-17).

Completion criteria: a textured OBJ imports its geometry with a notice; quads are triangulated
and reported; negative indices are resolved. Reference: the T4 format set ("every sphere_* file
imports to the V and F of expected_sphere.jarr") and cube_quads (8 vertices, 6 quads -> 12
triangles, area 9600, volume 64000).

Triangulation invariants (ALG-25): k - 2 triangles, all wound like the polygon, union = polygon.
Polygons with integer coordinates in z = 0 project exactly (ê₁ = x, ê₂ = ±y), so the checks are
exact: every triangle turns strictly the polygon's way, the doubled areas add up to the
polygon's, and every polygon edge is used once and every diagonal twice in opposite directions.
"""

from collections import Counter
import math
from pathlib import Path

from hypothesis import assume, given, settings
from hypothesis import strategies as st
import numpy as np
from numpy.typing import NDArray
import pytest

from jude_kernel.core import KernelContractError, decode_mesh
from jude_kernel.k01_io import FileFormat, detect_bytes, parse_obj
from jude_kernel.k01_io.obj_parse import MAX_POLYGON, triangulate_face
from jude_kernel.shared.polygon import SIMPLE, _simple_polygon

FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
T4 = FIXTURES / "T4" / "format_set"
CAP = 1_000_000


def obj(text: str) -> bytes:
    return text.encode()


def ok(
    data: bytes, cap: int = CAP
) -> tuple[NDArray[np.float64], NDArray[np.int64], dict[str, int]]:
    p = parse_obj(data, max_faces=cap)
    assert p.reason_code is None, p.detail
    assert p.vertices is not None and p.faces is not None
    return p.vertices, p.faces, dict(p.notices)


def refused(data: bytes, cap: int = CAP) -> tuple[str | None, str]:
    p = parse_obj(data, max_faces=cap)
    assert p.vertices is None and p.faces is None
    return p.reason_code, p.detail


def twice_area(pts: list[tuple[int, int]]) -> int:
    k = len(pts)
    return sum(pts[i][0] * pts[(i + 1) % k][1] - pts[(i + 1) % k][0] * pts[i][1] for i in range(k))


def check_triangulation(pts: list[tuple[int, int]], tris: NDArray[np.int64]) -> None:
    """Exact ALG-25 invariants for an integer polygon (either orientation)."""
    k, sign = len(pts), (1 if twice_area(pts) > 0 else -1)
    assert tris.shape == (k - 2, 3)
    total = 0
    edges: Counter[tuple[int, int]] = Counter()
    for a, b, c in tris.tolist():
        (ax, ay), (bx, by), (cx, cy) = pts[a], pts[b], pts[c]
        doubled = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        assert doubled * sign > 0  # wound like the polygon, never inverted or flat
        total += doubled
        edges.update([(a, b), (b, c), (c, a)])
    assert total == twice_area(pts)  # the triangles cover exactly the polygon's area
    for i in range(k):  # each boundary edge once, in the polygon's direction
        assert edges.pop((i, (i + 1) % k)) == 1
    for (a, b), n in edges.items():  # each diagonal twice: once each way
        assert n == 1 and edges[(b, a)] == 1


def planar(pts: list[tuple[int, int]]) -> NDArray[np.float64]:
    return np.array([[x, y, 0.0] for x, y in pts], dtype=np.float64)


# --- completion criteria -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["sphere.obj", "sphere_negative_indices.obj", "sphere_texture_refs.obj"]
)
def test_completion_criterion_t4_obj_files_give_the_reference_v_and_f(name: str) -> None:
    reference = decode_mesh((T4 / "expected_sphere.jarr").read_bytes())
    data = (T4 / name).read_bytes()
    assert detect_bytes(data).format is FileFormat.OBJ
    v, f, _ = ok(data)
    assert np.array_equal(v, reference.V) and np.array_equal(f, reference.F)


def test_completion_criterion_textured_obj_imports_geometry_with_notice() -> None:
    _, _, notices = ok((T4 / "sphere_texture_refs.obj").read_bytes())
    assert notices["texture_coordinates"] >= 1 and notices["normals"] >= 1
    assert notices["groups"] == 1  # the "o fixture" line
    text = "mtllib a.mtl\nusemtl skin\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\n" \
           "vn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n"  # fmt: skip
    v, f, notices = ok(obj(text))
    assert v.shape == (3, 3) and f.tolist() == [[0, 1, 2]]
    assert notices == {"materials": 2, "normals": 1, "texture_coordinates": 3}


def test_completion_criterion_quads_triangulated_and_reported() -> None:
    v, f, notices = ok((T4 / "cube_quads.obj").read_bytes())
    assert (v.shape[0], f.shape[0]) == (8, 12)
    assert notices == {"groups": 1, "polygons_fan": 6, "polygons_triangulated": 6}
    # truth: area 9600, volume 64000 (outward winding kept from the quads)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    cross = np.cross(b - a, c - a)
    assert math.fsum(np.linalg.norm(cross, axis=1).tolist()) / 2 == 9600.0
    assert math.fsum(np.einsum("ij,ij->i", a, cross).tolist()) / 6 == 64000.0


def test_completion_criterion_negative_indices_resolved() -> None:
    text = "v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\nv 1 1 0\nf -3 -1 -2\nf 2//1 4//1 -2\n"
    _, f, _ = ok(obj(text))
    assert f.tolist() == [[0, 1, 2], [1, 3, 2], [1, 3, 2]]


# --- triangulation (IDR-17, ALG-25) ---------------------------------------------------------------

CONCAVE_QUAD = [(0, 0), (4, 0), (1, 1), (0, 4)]  # a fan from vertex 2 would invert
ARROW = [(0, 0), (4, 2), (0, 4), (1, 2)]  # reflex at the last vertex: fan from 0 overlaps
COMB = [(0, 0), (10, 0), (10, 5), (9, 5), (9, 1), (7, 1), (7, 5), (6, 5), (6, 1), (4, 1),
        (4, 5), (3, 5), (3, 1), (1, 1), (1, 5), (0, 5)]  # fmt: skip
SPIRAL = [(0, 0), (12, 0), (12, 12), (2, 12), (2, 4), (8, 4), (8, 8), (6, 8), (6, 6), (4, 6),
          (4, 10), (10, 10), (10, 2), (0, 2)]  # fmt: skip


@pytest.mark.parametrize(
    ("pts", "rule"),
    [
        ([(0, 0), (2, 0), (2, 2), (0, 2)], "fan"),
        ([(0, 0), (4, 0), (6, 3), (3, 6), (-1, 3)], "fan"),
        (CONCAVE_QUAD, "ear_clipped"),
        (ARROW, "ear_clipped"),
        (COMB, "ear_clipped"),
        (SPIRAL, "ear_clipped"),
    ],
)
@pytest.mark.parametrize("clockwise", [False, True])
def test_convex_polygons_fan_and_others_are_ear_clipped(
    pts: list[tuple[int, int]], rule: str, clockwise: bool
) -> None:
    pts = pts[::-1] if clockwise else pts
    tris, used = triangulate_face(planar(pts))
    assert used == rule
    check_triangulation(pts, tris)


def test_a_plain_fan_would_invert_the_arrow() -> None:
    """Why IDR-17 needs ear clipping: fan (0, i, i+1) from the arrow's tip overlaps itself."""
    pts = ARROW[2:] + ARROW[:2]  # start at a vertex whose fan crosses the reflex corner
    with pytest.raises(AssertionError):
        check_triangulation(pts, np.array([[0, 1, 2], [0, 2, 3]]))
    check_triangulation(pts, triangulate_face(planar(pts))[0])


@settings(max_examples=150, deadline=None)
@given(
    st.integers(min_value=4, max_value=24).flatmap(
        lambda k: st.lists(st.integers(min_value=3, max_value=60), min_size=k, max_size=k)
    ),
    st.booleans(),
)
def test_star_shaped_polygons_triangulate_exactly(radii: list[int], clockwise: bool) -> None:
    k = len(radii)
    pts = [(round(r * math.cos(2 * math.pi * i / k)), round(r * math.sin(2 * math.pi * i / k)))
           for i, r in enumerate(radii)]  # fmt: skip
    pts = pts[::-1] if clockwise else pts
    x = np.array([p[0] for p in pts], np.float64)
    y = np.array([p[1] for p in pts], np.float64)
    assume(_simple_polygon(x, y) == SIMPLE and twice_area(pts) != 0)
    tris, rule = triangulate_face(planar(pts))
    assert rule in ("fan", "ear_clipped")
    check_triangulation(pts, tris)


@settings(max_examples=60, deadline=None)
@given(st.floats(-math.pi, math.pi), st.floats(-math.pi, math.pi), st.booleans())
def test_tilted_polygons_keep_their_winding(yaw: float, pitch: float, clockwise: bool) -> None:
    """The best-fit (Newell) plane of a rotated polygon gives the same triangulation pattern."""
    pts = SPIRAL[::-1] if clockwise else SPIRAL
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    rot = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]]) @ np.array(
        [[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]]
    )
    points = planar(pts) @ rot.T + np.array([100.0, -50.0, 20.0])
    tris, rule = triangulate_face(points)
    assert rule == "ear_clipped"
    normal = rot @ np.array([0.0, 0.0, 1.0 if not clockwise else -1.0])
    a, b, c = points[tris[:, 0]], points[tris[:, 1]], points[tris[:, 2]]
    assert np.all(np.cross(b - a, c - a) @ normal > 0)  # all wound like the polygon
    check_triangulation(pts, tris)  # same combinatorics as the exact planar case


@pytest.mark.parametrize(
    "pts",
    [
        [(0, 0), (2, 2), (2, 0), (0, 2)],  # bow-tie: self-crossing
        [(0, 0), (1, 0), (2, 0), (3, 0)],  # all collinear: zero Newell normal
        [(0, 0), (2, 0), (2, 0), (0, 2)],  # repeated vertex
    ],
)
def test_non_simple_polygons_are_fanned_and_counted(pts: list[tuple[int, int]]) -> None:
    lines = [f"v {x} {y} 0" for x, y in pts] + ["f 1 2 3 4"]
    _, f, notices = ok(obj("\n".join(lines) + "\n"))
    assert f.tolist() == [[0, 1, 2], [0, 2, 3]]  # kept for FN-KVL-02 to report
    assert notices == {"polygons_not_simple": 1, "polygons_triangulated": 1}


# --- grammar -------------------------------------------------------------------------------------


def test_comments_continuations_crlf_bom_and_tabs() -> None:
    text = "﻿# header\r\nv 0 0 0 # origin\r\nv\t1 0 0\r\nv 0 \\\r\n 1 0\r\n\r\nf 1 \\\n2 3\n"
    v, f, _ = ok(obj(text))
    assert v.tolist() == [[0, 0, 0], [1, 0, 0], [0, 1, 0]] and f.tolist() == [[0, 1, 2]]


def test_w_and_vertex_colours_are_ignored_with_notices() -> None:
    text = "v 0 0 0 1\nv 1 0 0 0.5\nv 0 1 0 0.2 0.4 0.6\nf 1 2 3\n"
    v, _, notices = ok(obj(text))
    assert v.tolist() == [[0, 0, 0], [1, 0, 0], [0, 1, 0]]  # w never divides
    assert notices == {"vertex_colors": 1, "w_not_one": 1}


def test_ignored_records_are_counted_by_kind() -> None:
    text = ("v 0 0 0\nv 1 0 0\nv 0 1 0\ng a\ns 1\nl 1 2\np 1\ncstype bezier\ndeg 3\n"
            "lod 1\nf 1 2 3\n")  # fmt: skip
    _, _, notices = ok(obj(text))
    assert notices == {"display_attributes": 1, "free_form": 2, "groups": 2, "lines": 1,
                       "points": 1}  # fmt: skip


def test_numbers_are_parsed_exactly_as_float64() -> None:
    v, _, _ = ok(obj("v 1e-3 -2.5E+2 .125\nv 0.1 +3 -0\nv 7 8 9\nf 1 2 3\n"))
    assert v.tolist() == [[0.001, -250.0, 0.125], [0.1, 3.0, -0.0], [7.0, 8.0, 9.0]]


def test_parsing_is_deterministic_and_read_only() -> None:
    data = (T4 / "cube_quads.obj").read_bytes()
    a, b = parse_obj(data, max_faces=CAP), parse_obj(data, max_faces=CAP)
    assert a.vertices is not None and a.faces is not None and b.faces is not None
    assert a.faces.tobytes() == b.faces.tobytes() and a.notices == b.notices
    assert not a.vertices.flags.writeable and not a.faces.flags.writeable


# --- refusals (one per code) ---------------------------------------------------------------------

TRIANGLE = "v 0 0 0\nv 1 0 0\nv 0 1 0\n"


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        (TRIANGLE + "f 0 1 2\n", "line 4: index 0"),
        (TRIANGLE + "f 1 2 4\n", "line 4: vertex 4 does not exist"),
        (TRIANGLE + "f -4 -2 -1\n", "line 4: relative index -4"),
        (TRIANGLE + "f 1 2\n", "line 4: a face needs 3"),
        (TRIANGLE + "f 1/1/1/1 2 3\n", "malformed face reference"),
        (TRIANGLE + "f 1/ 2 3\n", "malformed face reference"),
        (TRIANGLE + "f 1/x 2 3\n", "not an index"),
        (TRIANGLE + "f 1.0 2 3\n", "not an index"),
        ("v 0 0\n", "line 1: v needs x y z"),
        ("v 0 0 0 1 2\n", "line 1: v needs x y z"),
        ("v 0,5 0 0\n", "not a number"),
        ("v 0x1p3 0 0\n", "not a number"),
        (TRIANGLE + "bogus 1\nf 1 2 3\n", "line 4: unknown keyword"),
    ],
)
def test_malformed_input_is_file_unreadable_with_its_line(text: str, detail: str) -> None:
    code, got = refused(obj(text))
    assert code == "FILE_UNREADABLE" and detail in got


@pytest.mark.parametrize("bad", ["nan", "-inf", "Infinity", "1e999"])
def test_non_finite_coordinates_are_refused(bad: str) -> None:
    assert refused(obj(f"v 0 {bad} 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"))[0] == "NON_FINITE_COORDINATES"


@pytest.mark.parametrize("text", ["", "# only a comment\n", TRIANGLE, TRIANGLE + "l 1 2\n"])
def test_a_file_without_faces_is_empty(text: str) -> None:
    assert refused(obj(text)) == ("FILE_EMPTY", "no faces")


def test_the_face_cap_counts_triangles_after_splitting() -> None:
    data = (T4 / "cube_quads.obj").read_bytes()
    assert ok(data, cap=12)[1].shape[0] == 12
    assert refused(data, cap=11) == ("FACE_LIMIT", "more than 11 triangles")


def test_huge_polygons_are_refused_before_any_work() -> None:
    k = MAX_POLYGON + 1
    text = (
        "".join(f"v {i} {i * i} 0\n" for i in range(k))
        + "f "
        + " ".join(str(i + 1) for i in range(k))
        + "\n"
    )
    code, detail = refused(obj(text))
    assert code == "FILE_UNREADABLE" and f"face with {k} vertices" in detail


@pytest.mark.parametrize("cap", [0, -1, True, 1.5, None])
def test_the_face_cap_has_no_default(cap: object) -> None:
    with pytest.raises(KernelContractError, match="max_faces"):
        parse_obj(b"", max_faces=cap)  # type: ignore[arg-type]
