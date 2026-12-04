"""XC-EXP-02 probe (X-02, synthetic part), run inside the experiment image.

  bench.py agree CASE          our count vs CGAL's on one case -> one JSON line
  bench.py time CASE RUNS      median / p95 of both detectors on one case
  bench.py incremental CASE RUNS   full vs incremental mode after a local edit
  bench.py series RUNS         every case of every kind, each in a fresh process
  bench.py list                the cases

Ours: ``jude_kernel.k02_validate.self_intersections`` (FN-KVL-05; BVH broad phase, exact
predicates, rational fallback). Oracle: CGAL Polygon Mesh Processing ``self_intersections`` on
a Polyhedron_3 (Epick: exact predicates), the CI oracle of TSK-OPS-07-C. CGAL's Polyhedron_3
holds only manifold, consistently oriented meshes: where it drops faces the case is reported as
"oracle cannot hold", never compared.

Inputs are synthetic only (SEC-17): the T3 defect fixtures and meshes generated here with the
fixture generator (icospheres, ellipsoids, a torus; ghost shells at a sweep of gaps and
offsets, down to one ulp and an exact duplicate; vertex folds).
"""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time
from typing import Any

import numpy as np
from numpy.typing import NDArray

ROOT = Path(os.environ.get("X02_ROOT", "/opt/x02"))
PAIRS = 10**10  # work budget large enough never to stop (test value; the cap is TQ-22)
Mesh = tuple[NDArray[np.float64], NDArray[np.int32]]

T3 = ["self_intersection", "ghost_layer", "ghost_layer_crossing", "duplicate_faces",
      "duplicate_vertices", "extra_component", "flipped_faces", "hole_one_ring",
      "nonmanifold_edge", "nonmanifold_vertex", "degenerate_faces"]  # fmt: skip
GAPS = [1.5, 0.5, 0.1, 1e-3, 1e-6]
SHIFTS = [1.0, 1.6, 3.0, 10.0]  # inner shell (gap 1.5) moved sideways: 1.0 stays inside
FOLDS = [0, 7, 40, 100]


def _numba_cache() -> None:
    src, dst = ROOT / "numba-cache", Path(os.environ["NUMBA_CACHE_DIR"])
    if src.is_dir() and not dst.exists():
        shutil.copytree(src, dst)


def _p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def _sphere(level: int, r: float = 75.0) -> Mesh:
    from jude_fixtures.geometry import icosphere

    v, f = icosphere(level, r)
    return np.asarray(v, np.float64), np.asarray(f, np.int32)


def _two(a: Mesh, b: Mesh) -> Mesh:
    return np.concatenate([a[0], b[0]]), np.concatenate([a[1], b[1] + a[0].shape[0]])


def build(case: str) -> Mesh:
    """The mesh of a case name (see ``cases``)."""
    from jude_fixtures.geometry import ellipsoid, torus
    from jude_kernel.core import decode_mesh

    kind, _, arg = case.partition(":")
    if kind == "T3":
        m = decode_mesh((ROOT / "fixtures" / "T3" / arg / "mesh.jarr").read_bytes())
        return np.array(m.V), np.array(m.F, np.int32)
    if kind == "sphere":
        return _sphere(int(arg))
    if kind == "ellipsoid":
        v, f = ellipsoid(int(arg), 95.0, 75.0, 70.0, rot=(0.6, 0.8))
        return np.asarray(v, np.float64), np.asarray(f, np.int32)
    if kind == "torus":
        v, f = torus(60.0, 20.0, 96, 48)
        return np.asarray(v, np.float64), np.asarray(f, np.int32)
    if kind == "ghost_gap":  # outer shell + an inner copy, radially inset by the gap
        level, gap = arg.split("@")
        out = _sphere(int(level))
        return _two(out, (out[0] * ((75.0 - float(gap)) / 75.0), out[1]))
    if kind == "ghost_shift":  # inner shell (gap 1.5) moved sideways by the shift
        out = _sphere(3)
        inner = out[0] * (73.5 / 75.0) + np.array([float(arg), 0.0, 0.0])
        return _two(out, (inner, out[1]))
    if kind == "ghost_ulp":  # every inner coordinate one ulp towards zero
        out = _sphere(int(arg))
        return _two(out, (np.nextafter(out[0], 0.0), out[1]))
    if kind == "ghost_duplicate":  # an exact copy with its own vertices: coincident faces
        out = _sphere(int(arg))
        return _two(out, (out[0].copy(), out[1]))
    if kind == "fold":  # one vertex pushed through the opposite side (as T3/self_intersection)
        v, f = _sphere(3)
        v = v.copy()
        v[int(arg)] = -1.5 * v[int(arg)]
        return v, f
    raise SystemExit(f"unknown case {case}")


def cases() -> dict[str, list[str]]:
    clean = ["sphere:3", "sphere:4", "sphere:5", "ellipsoid:4", "torus:"]
    ghosts = ([f"ghost_gap:3@{g}" for g in GAPS] + [f"ghost_shift:{s}" for s in SHIFTS]
              + ["ghost_ulp:3", "ghost_duplicate:2"])  # fmt: skip
    return {
        "agree": [*(f"T3:{n}" for n in T3), *clean, *ghosts, *(f"fold:{k}" for k in FOLDS)],
        "time": [*(f"sphere:{s}" for s in range(3, 8)),
                 *(f"ghost_gap:{s}@0.5" for s in range(3, 7))],
        "incremental": [f"sphere:{s}" for s in range(4, 8)],
    }  # fmt: skip


def cgal(v: NDArray[np.float64], f: NDArray[np.int32]) -> tuple[Any, bool]:
    """(Polyhedron_3, holds all faces) of a mesh, without its index-degenerate faces."""
    from CGAL.CGAL_Kernel import Point_3
    import CGAL.CGAL_Polygon_mesh_processing as pmp
    from CGAL.CGAL_Polyhedron_3 import Polyhedron_3

    proper = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    poly = Polyhedron_3()
    pmp.polygon_soup_to_polygon_mesh([Point_3(*map(float, p)) for p in v],
                                     [[int(i) for i in t] for t in proper], poly)  # fmt: skip
    return poly, poly.size_of_facets() == proper.shape[0]


def cgal_count(poly: Any) -> int:
    import CGAL.CGAL_Polygon_mesh_processing as pmp

    pairs: list[Any] = []
    pmp.self_intersections(poly, pairs)
    return len(pairs)


def agree(case: str) -> dict[str, Any]:
    from jude_kernel.k02_validate import self_intersections

    v, f = build(case)
    t0 = time.perf_counter()
    ours = self_intersections(v, f, max_pairs=PAIRS)
    t_ours = time.perf_counter() - t0  # a first call: includes the numba cache load
    poly, holds = cgal(v, f)
    out: dict[str, Any] = {
        "kind": "agree", "case": case, "faces": int(f.shape[0]), "ours": ours.count,
        "candidate_pairs": ours.candidate_pairs, "degenerate_faces": ours.degenerate_faces,
        "oracle_holds": holds, "ours_first_call_s": t_ours,
    }  # fmt: skip
    if holds:
        t0 = time.perf_counter()
        out["cgal"] = cgal_count(poly)
        out["cgal_first_call_s"] = time.perf_counter() - t0
        out["agree"] = out["cgal"] == ours.count
    return out


def timing(case: str, runs: int) -> dict[str, Any]:
    from jude_kernel.k02_validate import self_intersections

    v, f = build(case)
    first = self_intersections(v, f, max_pairs=PAIRS)  # warm-up (numba from the cache)
    ours = []
    for _ in range(runs):
        t0 = time.perf_counter()
        r = self_intersections(v, f, max_pairs=PAIRS)
        ours.append(time.perf_counter() - t0)
        if r.count != first.count:
            raise SystemExit(f"{case}: our count changed between runs")
    t0 = time.perf_counter()
    poly, holds = cgal(v, f)
    build_s = time.perf_counter() - t0
    theirs = []
    counts = set()
    for _ in range(runs):
        t0 = time.perf_counter()
        counts.add(cgal_count(poly))
        theirs.append(time.perf_counter() - t0)
    return {
        "kind": "time", "case": case, "faces": int(f.shape[0]), "runs": runs,
        "count": first.count, "cgal_count": sorted(counts), "oracle_holds": holds,
        "candidate_pairs": first.candidate_pairs,
        "ours_median_s": statistics.median(ours), "ours_p95_s": _p95(ours), "ours_s": ours,
        "cgal_median_s": statistics.median(theirs), "cgal_p95_s": _p95(theirs),
        "cgal_s": theirs, "cgal_build_s": build_s,
    }  # fmt: skip


def incremental(case: str, runs: int) -> dict[str, Any]:
    """A local edit near the anterior pole: full vs incremental re-check (FN-KVL-05.4)."""
    from jude_kernel.k02_validate import self_intersections

    v, f = build(case)
    centre = np.array([75.0, 0.0, 0.0])
    moved = np.flatnonzero(np.linalg.norm(v - centre, axis=1) <= 15.0)
    faces = np.flatnonzero(np.isin(f, moved).any(axis=1))
    out: dict[str, Any] = {"kind": "incremental", "case": case, "faces": int(f.shape[0]),
                           "edited_vertices": int(moved.size), "edited_faces": int(faces.size),
                           "runs": runs}  # fmt: skip
    edits = {"bump": v.copy(), "fold": v.copy()}
    edits["bump"][moved] *= 75.5 / 75.0  # 0.5 mm outward: no new intersection
    edits["fold"][moved[0]] = -1.5 * v[moved[0]]  # pushed through: intersections near it
    for name, ve in edits.items():
        full = self_intersections(ve, f, max_pairs=PAIRS)
        inc = self_intersections(ve, f, max_pairs=PAIRS, faces=faces)
        if full.pairs is None or inc.pairs is None:
            raise SystemExit(f"{case}/{name}: over the work budget")
        touching = {tuple(p) for p in full.pairs.tolist() if p[0] in set(faces.tolist())
                    or p[1] in set(faces.tolist())}  # fmt: skip
        tf, ti = [], []
        for _ in range(runs):
            t0 = time.perf_counter()
            self_intersections(ve, f, max_pairs=PAIRS)
            tf.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            self_intersections(ve, f, max_pairs=PAIRS, faces=faces)
            ti.append(time.perf_counter() - t0)
        out[name] = {
            "full_count": full.count, "incremental_count": inc.count,
            "equal_on_edited_faces": {tuple(p) for p in inc.pairs.tolist()} == touching,
            "full_median_s": statistics.median(tf), "full_p95_s": _p95(tf),
            "incremental_median_s": statistics.median(ti), "incremental_p95_s": _p95(ti),
            "incremental_candidate_pairs": inc.candidate_pairs,
        }  # fmt: skip
    return out


def series(runs: int) -> None:
    for kind, names in cases().items():
        for case in names:
            args = [kind, case] if kind == "agree" else [kind, case, str(runs)]
            done = subprocess.run([sys.executable, __file__, *args], capture_output=True,
                                  text=True, check=False)  # fmt: skip
            if done.returncode != 0:
                print(json.dumps({"kind": kind, "case": case, "error": done.stderr[-1500:]}),
                      flush=True)  # fmt: skip
            else:
                print(done.stdout.strip(), flush=True)


def _digest(case: str) -> str:
    v, f = build(case)
    return hashlib.sha256(v.tobytes() + f.astype("<i4").tobytes()).hexdigest()


if __name__ == "__main__":
    _numba_cache()
    cmd = sys.argv[1]
    if cmd == "agree":
        print(json.dumps({**agree(sys.argv[2]), "input_sha256": _digest(sys.argv[2])}))
    elif cmd == "time":
        print(json.dumps(timing(sys.argv[2], int(sys.argv[3]))))
    elif cmd == "incremental":
        print(json.dumps(incremental(sys.argv[2], int(sys.argv[3]))))
    elif cmd == "series":
        series(int(sys.argv[2]))
    elif cmd == "list":
        print(json.dumps(cases()))
    else:
        raise SystemExit(f"unknown command {cmd}")
