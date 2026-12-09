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
   The completion handler in the API records it on the scan (FN-SCN-02 step 5).

Refusals are the readers' catalogued codes: UNSUPPORTED_TYPE or FILE_UNREADABLE (unknown or
broken content), FILE_EMPTY, FACE_LIMIT, NON_FINITE_COORDINATES. A refused file is
deterministic, so the job fails without retry and the scan is marked rejected with the code.
"""

from collections.abc import Callable, Mapping
from typing import Any, Final

from jude_kernel.core import Frame, MeshArrays, OpResult, OpStatus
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
from jude_kernel.version import KERNEL_VERSION
from jude_worker.jobs.blob_io import INPUT_BLOBS

SCAN_PARSE: Final = "scan.parse.v1"
OUTPUT: Final = "scan_original"


def _result(
    image_digest: str,
    status: OpStatus,
    *,
    outputs: Mapping[str, MeshArrays] | None = None,
    report: Mapping[str, Any] | None = None,
    reason: str | None = None,
) -> OpResult:
    return OpResult(
        status=status,
        op_type="scan.parse",
        op_version=1,
        outputs=dict(outputs or {}),
        report=dict(report or {}),
        reason_code=reason,
        kernel_version=KERNEL_VERSION,
        image_digest=image_digest,
        lib_versions=lib_versions(),
    )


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
                   **imported.stats.as_json()}  # fmt: skip
        if mesh.frame is not Frame.F_FILE:  # pragma: no cover - FN-KIO-05 builds F_file meshes
            raise AssertionError("imported meshes are in F_file")
        return _result(image_digest, OpStatus.OK, outputs={OUTPUT: mesh}, report=report)

    return handle
