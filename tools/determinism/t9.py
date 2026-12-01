"""T9 reference designs and their golden hashes (FN-OPS-04, TSK-OPS-04-C; VER-07, TD-19).

    python tools/determinism/t9.py check     # regenerate every design once, compare with T9
    python tools/determinism/t9.py write     # recompute the goldens (a reviewed change)

A design is what a design version records: the original scan (a committed T1 phantom, read
as F_file), the confirmed unit (op ``units.to_mm``), the cleanup ops, the confirmed frame
F_scan → F_anat, the design ops and the closure. The kernel replays it (FN-KRP-01). The
golden values are the SHA-256 of the original, of scan_prepared and of the final geometry
(FN-KRP-02).

**What is covered.** Today the shipped registry holds ``units.to_mm`` only. The ten designs
therefore vary the phantom, the unit and the frame; their cleanup and design op lists are
empty. A K task that lands an op adds designs that use it, in the same change. A changed
golden means the regenerated geometry changed: the PR must say why (R-29).
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np

from jude_kernel import KERNEL_VERSION
from jude_kernel.core import REGISTRY, Frame, MeshArrays
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k03_frames import RigidTransform
from jude_kernel.k08_replay import LoggedOp, ReplayResult, mesh_geometry_sha256, replay

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
T9 = FIXTURES / "T9" / "reference_designs.json"
DIGEST = "sha256:" + "0" * 64  # replay needs an image digest; it is not part of any hash

# (id, phantom, unit, rotation axis, angle in radians, translation in mm)
DESIGNS: list[tuple[str, str, str, tuple[float, float, float], float, tuple[float, ...]]] = [
    ("T9-01", "icosphere_s4_r75", "mm", (0, 0, 1), 0.0, (0.0, 0.0, 0.0)),
    ("T9-02", "icosphere_s4_r75", "cm", (0, 0, 1), 0.0, (0.0, 0.0, 0.0)),
    ("T9-03", "icosphere_s5_r75", "mm", (0, 0, 1), math.pi / 6, (1.5, -2.0, 0.25)),
    ("T9-04", "ellipsoid_s4", "mm", (1, 1, 1), 1.0, (-3.0, 4.5, 10.0)),
    ("T9-05", "ellipsoid_asym_s4", "inch", (1, 0, 0), 0.7, (0.0, 0.0, -12.0)),
    ("T9-06", "torus_R60_r20", "mm", (0, 1, 0), 2.0, (5.0, 5.0, 5.0)),
    ("T9-07", "torus_R60_r20", "m", (0, 0, 1), -0.4, (0.0, 0.0, 0.0)),
    ("T9-08", "ellipsoid_asym_s4", "mm", (1, 2, 3), 0.3, (7.25, -1.0, 2.0)),
    ("T9-09", "icosphere_s5_r75", "cm", (0, 1, 1), 1.2, (0.5, 0.5, 0.5)),
    ("T9-10", "ellipsoid_s4", "inch", (0, 0, 1), 0.0, (100.0, 0.0, -50.0)),
]


def rotation(axis: tuple[float, float, float], angle: float) -> list[list[float]]:
    """Rodrigues' formula in float64; rigid to rounding, far inside the 1e-9 guard (DS-06)."""
    k = np.array(axis, dtype=np.float64)
    k = k / math.sqrt(float(k @ k))
    kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    r = np.eye(3) + math.sin(angle) * kx + (1.0 - math.cos(angle)) * (kx @ kx)
    return [[float(x) for x in row] for row in r]


def frame_matrix(axis: tuple[float, float, float], angle: float,
                 t: tuple[float, ...]) -> list[float]:  # fmt: skip
    r = rotation(axis, angle)
    return [*r[0], t[0], *r[1], t[1], *r[2], t[2], 0.0, 0.0, 0.0, 1.0]


def original(phantom: str) -> tuple[MeshArrays, str]:
    data = (FIXTURES / "T1" / phantom / "mesh.stl").read_bytes()
    soup = parse_stl(data, detect_bytes(data).format, max_faces=10**7).soup  # type: ignore[arg-type]
    mesh = from_soup(soup, max_faces=10**7).mesh
    if mesh is None:
        raise SystemExit(f"T9: phantom {phantom} does not import")
    return mesh, hashlib.sha256(data).hexdigest()


def regenerate(spec: dict[str, Any], cache: dict[str, MeshArrays] | None = None) -> ReplayResult:
    mesh, _ = original(spec["source_phantom"])
    sha = mesh_geometry_sha256(mesh)
    frame = RigidTransform.create(np.array(spec["frame"]).reshape(4, 4),
                                  from_frame=Frame.F_SCAN, to_frame=Frame.F_ANAT)  # fmt: skip
    return replay(
        REGISTRY, original_sha=sha, blobs={sha: mesh},
        unit_op=LoggedOp("units.to_mm", 1, {"unit": spec["unit"]}),
        cleanup_ops=[LoggedOp(**op) for op in spec["cleanup_ops"]], frame=frame,
        design_ops=[LoggedOp(**op) for op in spec["design_ops"]],
        closure=None if spec["closure"] is None else LoggedOp(**spec["closure"]),
        cache=cache or {}, image_digest=DIGEST,
    )  # fmt: skip


def matches(spec: dict[str, Any], r: ReplayResult) -> bool:
    """The stored spec, replayed, gives exactly its golden hashes."""
    e = spec["expected"]
    return (r.reason_code, r.scan_prepared_sha, r.geometry_sha) == (
        None,
        e["scan_prepared_sha"],
        e["geometry_sha"],
    )


def build() -> dict[str, Any]:
    designs = []
    for did, phantom, unit, axis, angle, t in DESIGNS:
        mesh, file_sha = original(phantom)
        spec: dict[str, Any] = {
            "id": did, "source_phantom": phantom, "source_file_sha256": file_sha,
            "unit": unit, "frame": frame_matrix(axis, angle, t),
            "cleanup_ops": [], "design_ops": [], "closure": None,
        }  # fmt: skip
        r = regenerate(spec)
        if r.reason_code is not None:
            raise SystemExit(f"T9: {did} does not regenerate: {r.reason_code}")
        spec["expected"] = {"original_sha": mesh_geometry_sha256(mesh),
                            "scan_prepared_sha": r.scan_prepared_sha,
                            "geometry_sha": r.geometry_sha}  # fmt: skip
        designs.append(spec)
    return {
        "schema": "t9-reference-designs/1",
        "note": "Golden geometry hashes of the T9 reference designs (FN-OPS-04, VER-07). "
        "Regenerated by tools/determinism/t9.py; a changed golden is a reviewed change (R-29).",
        "kernel_version": KERNEL_VERSION,
        "designs": designs,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "write"])
    args = parser.parse_args(argv)
    if args.command == "write":
        fresh = build()
        T9.parent.mkdir(parents=True, exist_ok=True)
        T9.write_text(json.dumps(fresh, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {len(fresh['designs'])} designs to {T9.relative_to(ROOT)}")
        return 0
    stored = json.loads(T9.read_text(encoding="utf-8"))
    bad = [spec["id"] for spec in stored["designs"] if not matches(spec, regenerate(spec))]
    print("T9: all golden hashes reproduced" if not bad else f"T9: changed {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
