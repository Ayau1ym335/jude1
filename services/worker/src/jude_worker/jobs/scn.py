"""FN-SCN-02 Parse and import mesh, the ``scan.parse.v1`` job (TSK-SCN-02-J; FR-010, FR-015,
INT-01, INT-02, INT-03, INT-08, SEC-07; ALG-01).

Runs in the worker's sandbox (XC-FND-09: no files, no network, CPU and memory limits), on the
uploaded bytes the parent loaded and re-hashed (FN-BLB-01):

1. **Detect** the format from the content (FN-KIO-01), never from the file name (FR-010).
2. **Parse** with the matching reader: STL binary/ASCII (FN-KIO-02), OBJ (FN-KIO-03), PLY
   ASCII/binary (FN-KIO-04). Every reader enforces the face cap ``max_faces`` (the
   deployment's N, NFR-03) and refuses non-finite coordinates.
3. **Build** the indexed mesh (FN-KIO-05): exact vertex merge, index range, at least one face.
   The mesh stays in the file's frame and units (F_file); unit confirmation comes later
   (FN-SCN-04).
4. **Output** ``scan_original`` (jude-arr/1) and the import report: format, vertex and face
   counts, merged vertices, polygons triangulated and the parser's notices about what was
   ignored (``ignored``: texture coordinates, normals, colours, materials ..., with counts).
   The report also carries the bounding box in the file's units (``bbox_min``/``bbox_max``),
   from which FN-SCN-04 shows the extents under every candidate unit before the technician
   confirms one. The completion handler in the API records it on the scan (FN-SCN-02 step 5).

``scan.integrity.v1`` (FN-SCN-05): the integrity report of the scan in mm (``integrity_report``):
FN-KVL-01..06 counts, a self-intersection work budget ``max_pairs`` that is never defaulted, and
SELF_INTERSECTION_TIMEOUT (never 0) when the budget is exceeded.

``scan.size_check.v1`` (FN-SCN-08): the mm scan's sorted bounding-box extents against the
configured plausible range (sorted too), bounds included; ``not_configured`` while the setting
is NOT_SET. A warning or a notice, never a block.

``scan.to_mm.v1`` (FN-SCN-04 step 2; FN-KFR-01, ALG-30): the parsed mesh (F_file) scaled to mm by
the registered op ``units.to_mm`` v1 with the technician's confirmed ``unit``, which is never
defaulted (missing: PARAM_NOT_SET; unknown: PARAM_INVALID). Output ``scan_mm`` (jude-arr/1,
F_scan); the report has the unit, its factor, the op's identity and the mm bounding box.

Refusals are the readers' catalogued codes: UNSUPPORTED_TYPE or FILE_UNREADABLE (unknown or
broken content), FILE_EMPTY, FACE_LIMIT, NON_FINITE_COORDINATES. A refused file is
deterministic, so the job fails without retry and the scan is marked rejected with the code.
"""

from collections.abc import Callable, Mapping
import math
from typing import Any, Final

import numpy as np

from jude_kernel.core import Frame, MeshArrays, OpResult, OpStatus, decode_mesh, run
from jude_kernel.core.registry import REGISTRY
from jude_kernel.core.runner import lib_versions
from jude_kernel.k01_io import (
    FileFormat,
    detect_bytes,
    from_indexed,
    from_soup,
    parse_obj,
    parse_ply,
    parse_stl,
)
from jude_kernel.k01_io.indexed_mesh import IndexedMesh
from jude_kernel.k03_frames.units import UNITS_TO_MM
from jude_kernel.k08_replay import validate_params
from jude_kernel.version import KERNEL_VERSION
from jude_worker.jobs.blob_io import INPUT_BLOBS

SCAN_PARSE: Final = "scan.parse.v1"
OUTPUT: Final = "scan_original"
SCAN_TO_MM: Final = "scan.to_mm.v1"
MM_OUTPUT: Final = "scan_mm"


def _result(
    image_digest: str,
    status: OpStatus,
    *,
    outputs: Mapping[str, MeshArrays] | None = None,
    report: Mapping[str, Any] | None = None,
    reason: str | None = None,
    op_type: str = "scan.parse",
) -> OpResult:
    return OpResult(
        status=status,
        op_type=op_type,
        op_version=1,
        outputs=dict(outputs or {}),
        report=dict(report or {}),
        reason_code=reason,
        kernel_version=KERNEL_VERSION,
        image_digest=image_digest,
        lib_versions=lib_versions(),
    )


def bbox(mesh: MeshArrays) -> dict[str, list[float]]:
    """Per-axis minimum and maximum of the vertices (the mesh has at least one face)."""
    V = np.asarray(mesh.V, dtype=np.float64)  # noqa: N806 - DS-01
    return {"bbox_min": [float(x) for x in V.min(axis=0)],
            "bbox_max": [float(x) for x in V.max(axis=0)]}  # fmt: skip


def _notice_list(notices: Mapping[str, int]) -> tuple[str, ...]:
    return tuple(f"{name}={count}" for name, count in sorted(notices.items()))


def import_mesh(
    data: bytes, max_faces: int
) -> tuple[IndexedMesh | None, str | None, dict[str, Any]]:
    """(mesh, reason, report): steps 1-3 on the uploaded bytes."""
    detected = detect_bytes(data)
    fmt = detected.format
    if fmt is None:
        return None, detected.reason_code or "UNSUPPORTED_TYPE", {}
    report: dict[str, Any] = {"format": fmt.value}
    if fmt in (FileFormat.STL_BINARY, FileFormat.STL_ASCII):
        stl = parse_stl(data, fmt, max_faces=max_faces)
        if stl.soup is None:
            return None, stl.reason_code, {**report, "detail": stl.detail}
        return from_soup(stl.soup, max_faces=max_faces), None, report
    parsed: Any = (
        parse_obj(data, max_faces=max_faces)
        if fmt is FileFormat.OBJ
        else parse_ply(data, fmt, max_faces=max_faces)  # the PLY encodings remain
    )
    if parsed.vertices is None:
        return None, parsed.reason_code, {**report, "detail": parsed.detail}
    notices = dict(parsed.notices)
    polygons = int(notices.get("polygons_triangulated", 0))
    report["ignored"] = notices  # parser counts; ImportStats adds its own "notices" list
    mesh = from_indexed(parsed.vertices, parsed.faces, max_faces=max_faces,
                        polygons_triangulated=polygons, notices=_notice_list(notices))  # fmt: skip
    return mesh, None, report


def parse_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``scan.parse.v1`` handler, stamping results with ``image_digest``."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        max_faces = params.get("max_faces")
        if isinstance(max_faces, bool) or not isinstance(max_faces, int) or max_faces < 1:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_NOT_SET")
        (sha,) = payload["inputs"]
        imported, reason, report = import_mesh(payload[INPUT_BLOBS][sha], max_faces)
        if imported is None or imported.mesh is None:
            code = reason or (imported.reason_code if imported else None) or "FILE_UNREADABLE"
            return _result(image_digest, OpStatus.REJECTED, reason=code, report=report)
        mesh = imported.mesh
        assert imported.stats is not None  # noqa: S101 - set with the mesh
        report |= {"source_sha256": sha, "n_vertices": mesh.n_vertices, "n_faces": mesh.n_faces,
                   **imported.stats.as_json(), **bbox(mesh)}  # fmt: skip
        if mesh.frame is not Frame.F_FILE:  # pragma: no cover - FN-KIO-05 builds F_file meshes
            raise AssertionError("imported meshes are in F_file")
        return _result(image_digest, OpStatus.OK, outputs={OUTPUT: mesh}, report=report)

    return handle


def to_mm_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``scan.to_mm.v1`` handler: ``units.to_mm`` v1 on the parsed mesh."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        (sha,) = payload["inputs"]
        mesh = decode_mesh(payload[INPUT_BLOBS][sha])
        op_params = {"unit": params["unit"]} if "unit" in params else {}
        out = run(REGISTRY, UNITS_TO_MM, 1, {"mesh": mesh}, op_params,
                  validate=validate_params, image_digest=image_digest)  # fmt: skip
        stamp = {"op_type": UNITS_TO_MM, "op_version": 1, "source_sha256": sha}
        if out.status is not OpStatus.OK:
            return _result(image_digest, out.status, reason=out.reason_code,
                           report={**stamp, **out.report}, op_type="scan.to_mm")  # fmt: skip
        scan_mm = out.outputs["mesh"]
        report = {**stamp, **out.report, "n_vertices": scan_mm.n_vertices,
                  "n_faces": scan_mm.n_faces, "frame": scan_mm.frame.value,
                  **bbox(scan_mm)}  # fmt: skip
        return _result(image_digest, OpStatus.OK, outputs={MM_OUTPUT: scan_mm}, report=report,
                       op_type="scan.to_mm")  # fmt: skip

    return handle


SCAN_INTEGRITY: Final = "scan.integrity.v1"


def integrity_report(mesh: MeshArrays, max_pairs: int) -> tuple[dict[str, Any], str | None]:
    """FN-SCN-05 steps 1-2: the integrity metrics of the scan in mm, or the refusal code.

    The counts are the FN-KVL functions' own: topology (FN-KVL-01), degenerate faces (FN-KVL-02,
    exact, IDR-22), components (FN-KVL-03), orientation (FN-KVL-04), self-intersecting pairs
    (FN-KVL-05, within the work budget ``max_pairs``: over it the report is refused with
    SELF_INTERSECTION_TIMEOUT, never reported as 0) and closure / bounding box (FN-KVL-06).
    """
    from jude_kernel.k02_validate import (
        EPSILON_AREA_MM2,
        closure_metrics,
        connected_components,
        degenerate_faces,
        edge_topology,
        orientation,
        self_intersections,
    )

    v, f = np.asarray(mesh.V), np.asarray(mesh.F)
    crossing = self_intersections(v, f, max_pairs=max_pairs)
    if crossing.count is None:
        return {"candidate_pairs": crossing.candidate_pairs, "max_pairs": max_pairs}, (
            crossing.reason_code or "SELF_INTERSECTION_TIMEOUT")  # fmt: skip
    topo = edge_topology(v, f)
    degenerate = degenerate_faces(v, f)
    parts = connected_components(v, f)
    winding = orientation(v, f)
    closure = closure_metrics(v, f)
    extents = closure.extents_mm
    report = {
        "triangles": int(f.shape[0]),
        "vertices": int(v.shape[0]),
        "boundary_loops": len(topo.loops),
        "boundary_edges": topo.boundary_edges,
        "longest_loop_mm": topo.longest_loop_mm,
        "non_manifold_edges": topo.non_manifold_edges,
        "non_manifold_vertices": topo.non_manifold_vertices,
        "isolated_vertices": topo.isolated_vertices,
        "degenerate_faces": degenerate.degenerate_faces,
        "components": parts.components,
        "self_intersecting_pairs": crossing.count,
        "bbox_mm": None if extents is None else [float(e) for e in extents],
        "orientation_consistent": winding.inconsistent_edges == 0,
        "inconsistent_edges": winding.inconsistent_edges,
        "watertight": closure.watertight,
        "euler_characteristic": topo.euler_characteristic,
        "epsilon_area_mm2": EPSILON_AREA_MM2,
        "samples": {"self_intersections": list(crossing.samples),
                    "non_manifold_edges": [list(e) for e in topo.non_manifold_edge_samples],
                    "non_manifold_vertices": list(topo.non_manifold_vertex_samples)},
        "max_pairs": max_pairs,
    }  # fmt: skip
    return report, None


def integrity_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``scan.integrity.v1`` handler (FN-SCN-05): the integrity report of ``scan_mm``."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        max_pairs = params.get("max_pairs")
        if max_pairs is None:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_NOT_SET",
                           op_type="scan.integrity")  # fmt: skip
        if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID",
                           op_type="scan.integrity")  # fmt: skip
        (sha,) = payload["inputs"]
        mesh = decode_mesh(payload[INPUT_BLOBS][sha])
        report, reason = integrity_report(mesh, max_pairs)
        report["source_sha256"] = sha
        if reason is not None:
            return _result(image_digest, OpStatus.REJECTED, reason=reason, report=report,
                           op_type="scan.integrity")  # fmt: skip
        return _result(image_digest, OpStatus.OK, report=report, op_type="scan.integrity")

    return handle


SCAN_GATE: Final = "scan.gate.v1"
GATE_ACTIONS: Final = ("block", "warn")


def evaluate_gate(metrics: Mapping[str, Any], gate: Mapping[str, Any]) -> dict[str, Any] | None:
    """FN-SCN-06 steps 1-2, or None when the inputs do not fit (a metric not measured).

    Per configured metric m with threshold T and action a: pass if value <= T, else a (all MVP
    metrics are counts or lengths where larger is worse). Overall: block if any block, warn if
    any warn, else pass. The configured order is kept.
    """
    per_metric = []
    for item in gate["metrics"]:
        value = metrics.get(item["metric"])
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        result = "pass" if value <= item["threshold"] else item["action"]
        per_metric.append({"metric": item["metric"], "value": value,
                           "threshold": item["threshold"], "action": item["action"],
                           "result": result})  # fmt: skip
    results = {m["result"] for m in per_metric}
    overall = "block" if "block" in results else "warn" if "warn" in results else "pass"
    return {"overall": overall, "per_metric": per_metric}


def _valid_gate(gate: Any) -> bool:
    if not isinstance(gate, Mapping) or not isinstance(gate.get("metrics"), list):
        return False
    return all(
        isinstance(m, Mapping) and isinstance(m.get("metric"), str)
        and m.get("action") in GATE_ACTIONS
        and isinstance(m.get("threshold"), int | float) and not isinstance(m["threshold"], bool)
        and math.isfinite(m["threshold"])
        for m in gate["metrics"]
    )  # fmt: skip


def gate_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``scan.gate.v1`` handler (FN-SCN-06): no geometry, the report's metrics only."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        gate = params.get("quality_gate")
        if gate is None:  # the setting is NOT_SET: never a pass (DEC-029)
            return _result(image_digest, OpStatus.REJECTED, reason="CONFIG_NOT_SET",
                           op_type="scan.gate")  # fmt: skip
        metrics = params.get("metrics")
        if not _valid_gate(gate) or not isinstance(metrics, Mapping):
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID",
                           op_type="scan.gate")  # fmt: skip
        report = evaluate_gate(metrics, gate)
        if report is None:
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID",
                           op_type="scan.gate")  # fmt: skip
        report["config_version"] = params.get("config_version")
        return _result(image_digest, OpStatus.OK, report=report, op_type="scan.gate")

    return handle


SCAN_SIZE_CHECK: Final = "scan.size_check.v1"


def size_check(mesh: MeshArrays, plausible: Mapping[str, Any] | None) -> dict[str, Any]:
    """FN-SCN-08: the mm scan's bounding-box extents against the configured plausible range.

    No frame exists yet, so the extents are sorted, largest first (e1 >= e2 >= e3), and so are
    the configured minima and maxima; each extent is compared with its pair, bounds included.
    ``plausible`` None (NOT_SET) gives ``not_configured``: a notice, never a block.
    """
    from jude_kernel.k02_validate import closure_metrics

    extents = closure_metrics(np.asarray(mesh.V), np.asarray(mesh.F)).extents_mm
    sorted_extents = sorted((float(e) for e in extents or (0.0, 0.0, 0.0)), reverse=True)
    if plausible is None:
        return {"outcome": "not_configured", "extents_mm": sorted_extents}
    lo = sorted((float(x) for x in plausible["min"]), reverse=True)
    hi = sorted((float(x) for x in plausible["max"]), reverse=True)
    within = all(lo[k] <= sorted_extents[k] <= hi[k] for k in range(3))
    return {"outcome": "within" if within else "outside", "extents_mm": sorted_extents,
            "range_mm": {"min": lo, "max": hi}}  # fmt: skip


def _valid_range(value: Any) -> bool:
    def triple(x: Any) -> bool:
        return (isinstance(x, list) and len(x) == 3
                and all(isinstance(v, int | float) and not isinstance(v, bool) and v >= 0
                        for v in x))  # fmt: skip

    return isinstance(value, Mapping) and triple(value.get("min")) and triple(value.get("max"))


def size_check_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    """The ``scan.size_check.v1`` handler (FN-SCN-08)."""

    def handle(payload: Mapping[str, Any]) -> OpResult:
        params = payload.get("params", {})
        plausible = params.get("plausible_bbox_mm")  # absent: the setting is NOT_SET
        if plausible is not None and not _valid_range(plausible):
            return _result(image_digest, OpStatus.REJECTED, reason="PARAM_INVALID",
                           op_type="scan.size_check")  # fmt: skip
        (sha,) = payload["inputs"]
        report = size_check(decode_mesh(payload[INPUT_BLOBS][sha]), plausible)
        report |= {"source_sha256": sha, "config_version": params.get("config_version")}
        return _result(image_digest, OpStatus.OK, report=report, op_type="scan.size_check")

    return handle
