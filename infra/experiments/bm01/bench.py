"""XC-EXP-BM01 probe, run inside the experiment image.

  bench.py run INPUT OP RUNS   one fresh process -> one JSON line: RUNS timed calls after one
                               warm-up call; median / p95 / all times, peak RSS, output hash
  bench.py series RUNS         every (input, op) pair as its own fresh process
  bench.py list                the inputs and ops

Inputs are synthetic only: the T1 phantoms at s4…s8 and the T3 defect fixtures (holes, ghost
layers, flipped faces, self-intersection). Ops follow PERFORMANCE_REQUIREMENTS:
- ``import``: parse STL and build the indexed mesh (PM-04);
- one op per integrity check, plus the sequence of all four (PM-05);
- BVH build and 10 000 closest-point queries.

Peak RSS comes from ``ru_maxrss`` of the process (PM-11, BM-06). ``rss_input_kib`` is the peak
before the op ran (imports and the loaded input), so the op's own share is the difference.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import resource
import shutil
import statistics
import subprocess
import sys
import time
from typing import Any

ROOT = Path(os.environ.get("BM01_ROOT", "/opt/bm01"))
INPUTS = [
    *(f"T1/icosphere_s{s}_r75" for s in range(4, 9)),
    "T1/ellipsoid_s4", "T1/ellipsoid_s6", "T1/ellipsoid_asym_s4", "T1/ellipsoid_asym_s6",
    "T3/hole_one_ring", "T3/ghost_layer", "T3/ghost_layer_crossing", "T3/flipped_faces",
    "T3/self_intersection",
]  # fmt: skip
OPS = ["import", "topology", "degenerate", "orientation", "self_intersection", "integrity",
       "bvh_build", "bvh_closest"]  # fmt: skip
CAP = 2_000_000  # face cap for the parser in this experiment (OD-03 is not set: test value)
PAIRS = 10**9  # self-intersection work budget large enough never to stop (test value)


def _numba_cache() -> None:
    src, dst = ROOT / "numba-cache", Path(os.environ["NUMBA_CACHE_DIR"])
    if src.is_dir() and not dst.exists():
        shutil.copytree(src, dst)


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _rss_kib() -> int:
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)  # KiB on Linux


def _p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def run(name: str, op: str, runs: int) -> dict[str, Any]:
    import numpy as np

    from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
    from jude_kernel.k02_validate import (
        degenerate_faces,
        edge_topology,
        orientation,
        self_intersections,
    )
    from jude_kernel.k08_replay import mesh_geometry_sha256
    from jude_kernel.shared.bvh import build_bvh

    data = (ROOT / "fixtures" / name / "mesh.stl").read_bytes()

    def load() -> Any:
        parsed = parse_stl(data, detect_bytes(data).format, max_faces=CAP)
        return from_soup(parsed.soup, max_faces=CAP).mesh

    mesh = load()
    v, f = mesh.V, mesh.F
    rng = np.random.Generator(np.random.PCG64(20261201))
    queries = rng.normal(size=(10_000, 3)) * 80.0

    def integrity() -> Any:
        return (edge_topology(v, f).as_json(), degenerate_faces(v, f).as_json(),
                orientation(v, f).as_json(),
                self_intersections(v, f, max_pairs=PAIRS).as_json())  # fmt: skip

    calls = {
        "import": lambda: mesh_geometry_sha256(load()),
        "topology": lambda: edge_topology(v, f).as_json(),
        "degenerate": lambda: degenerate_faces(v, f).as_json(),
        "orientation": lambda: orientation(v, f).as_json(),
        "self_intersection": lambda: self_intersections(v, f, max_pairs=PAIRS).as_json(),
        "integrity": integrity,
        "bvh_build": lambda: int(build_bvh(v, f).n_nodes),
        "bvh_closest": lambda: hashlib.sha256(
            build_bvh(v, f).closest_points(queries).sqdist.tobytes()).hexdigest(),
    }  # fmt: skip
    fn = calls[op]
    rss_input = _rss_kib()
    first = fn()  # warm-up (numba from the build-time cache)
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t0)
        if _sha(out) != _sha(first):
            raise SystemExit(f"{name}/{op}: output changed between runs")
    return {
        "input": name, "op": op, "faces": int(f.shape[0]), "vertices": int(v.shape[0]),
        "input_sha256": hashlib.sha256(data).hexdigest(), "runs": runs,
        "median_s": statistics.median(times), "p95_s": _p95(times), "times_s": times,
        "rss_input_kib": rss_input, "rss_peak_kib": _rss_kib(), "output_sha256": _sha(first),
    }  # fmt: skip


def series(runs: int) -> None:
    for name in INPUTS:
        for op in OPS:
            done = subprocess.run([sys.executable, __file__, "run", name, op, str(runs)],
                                  capture_output=True, text=True, check=False)  # fmt: skip
            if done.returncode != 0:
                print(json.dumps({"input": name, "op": op, "error": done.stderr[-1500:]}),
                      flush=True)  # fmt: skip
            else:
                print(done.stdout.strip(), flush=True)


if __name__ == "__main__":
    _numba_cache()
    cmd = sys.argv[1]
    if cmd == "run":
        print(json.dumps(run(sys.argv[2], sys.argv[3], int(sys.argv[4]))))
    elif cmd == "series":
        series(int(sys.argv[2]))
    elif cmd == "list":
        print(json.dumps({"inputs": INPUTS, "ops": OPS}))
    else:
        raise SystemExit(f"unknown command {cmd}")
