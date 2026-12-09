"""Walking-skeleton jobs (XC-WSK-01; IDR-31): phantom STL -> closed positive -> export.

Two jobs prove the kernel path through the worker, using the registered ops where they exist:

``wsk.prepare.v1`` (input: the uploaded STL)
  1. import: format detection, STL parse, exact weld (FN-KIO-01/02/05) -> F_file mesh;
  2. ``units.to_mm`` v1 (FN-KFR-01) -> F_scan;
  3. the **test-only frame fixture** F_scan -> F_anat (IDR-31: no landmarks yet), a rigid
     matrix checked by the transform guard (FN-KFR-03);
  4. ``positive.close_base`` v1 (FN-KOP-06), which runs ``validate.solid`` (FN-KVL-07);
  5. the display LOD of the positive (FN-KOP-04).
  Outputs: ``scan_original`` (the imported F_file mesh, as FN-SCN-02 records it), ``scan_mm``,
  ``positive`` (jude-arr/1) and ``display_lod`` (jude-mesh/1). The
  report carries the positive's geometry hash, the params hash of its inputs (FN-KRP-03: the
  frame row id and config version come from the API) and the per-op reports.

``wsk.export.v1`` (input: the positive)
  1. the export frame F_anat -> F_export (test-only fixture), applied to the positive;
  2. binary STL (FN-KIO-06) and its re-import check within 1e-4 mm (FN-KIO-07): a failure
     rejects with REIMPORT_FAILED;
  3. the manifest (FN-KEX-01) over the exact STL bytes; MANIFEST_INCOMPLETE rejects.
  Files: ``export_stl`` and ``manifest``.

Every value (unit, face cap, matrices, base plane, budgets, statement texts) arrives in the job
params, which the API takes from the **test_only** configuration (FN-CFG-07 keeps it out of
production). Nothing is defaulted here.
"""

from collections.abc import Callable, Mapping
from typing import Any, Final

from jude_kernel.core import Frame, MeshArrays, OpResult, OpStatus, decode_mesh, run
from jude_kernel.core.registry import REGISTRY
from jude_kernel.core.runner import lib_versions
from jude_kernel.k01_io import detect_bytes, from_soup, parse_stl
from jude_kernel.k01_io.detect import FileFormat
from jude_kernel.k01_io.stl_binary import stl_header, write_binary_stl
from jude_kernel.k01_io.stl_reread import compare_export
from jude_kernel.k03_frames.transform import RigidTransform
from jude_kernel.k06_ops.display_lod import display_lod
from jude_kernel.k08_replay import validate_params
from jude_kernel.k08_replay.geometry_hash import mesh_geometry_sha256
from jude_kernel.k08_replay.params_hash import parameter_document, params_sha256
from jude_kernel.k09_export.manifest import build_manifest
from jude_kernel.version import KERNEL_VERSION
from jude_worker.jobs.blob_io import INPUT_BLOBS, JobOutput

WSK_PREPARE: Final = "wsk.prepare.v1"
WSK_EXPORT: Final = "wsk.export.v1"
STL_FORMATS: Final = (FileFormat.STL_BINARY, FileFormat.STL_ASCII)


def _stamp(
    image_digest: str,
    op_type: str,
    status: OpStatus,
    *,
    outputs: Mapping[str, MeshArrays] | None = None,
    report: Mapping[str, Any] | None = None,
    reason: str | None = None,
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


def _input(payload: Mapping[str, Any]) -> bytes:
    (sha,) = payload["inputs"]
    data: bytes = payload[INPUT_BLOBS][sha]
    return data


def prepare_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult]:
    def reject(code: str, report: Mapping[str, Any] | None = None) -> OpResult:
        return _stamp(image_digest, "wsk.prepare", OpStatus.REJECTED, reason=code, report=report)

    def handle(payload: Mapping[str, Any]) -> OpResult:
        p = payload["params"]
        data = _input(payload)
        detected = detect_bytes(data)
        if detected.format not in STL_FORMATS:
            return reject(detected.reason_code or "UNSUPPORTED_TYPE")
        assert detected.format is not None  # noqa: S101 - narrowed by STL_FORMATS
        parsed = parse_stl(data, detected.format, max_faces=p["max_faces"])
        if parsed.soup is None:
            return reject(parsed.reason_code or "FILE_UNREADABLE")
        imported = from_soup(parsed.soup, max_faces=p["max_faces"])
        if imported.mesh is None:
            return reject(imported.reason_code or "FILE_UNREADABLE")

        ops: list[dict[str, Any]] = []
        units = run(
            REGISTRY,
            "units.to_mm",
            1,
            {"mesh": imported.mesh},
            {"unit": p["unit"]},
            validate=validate_params,
            image_digest=image_digest,
        )
        if units.status is not OpStatus.OK:
            return reject(units.reason_code or "PARAM_INVALID", dict(units.report))
        scan_mm = units.outputs["mesh"]
        ops.append(
            {
                "seq": 1,
                "type": "units.to_mm",
                "op_version": 1,
                "params": {"unit": p["unit"]},
                "report": dict(units.report),
            }
        )

        frame = RigidTransform.create(
            p["frame_matrix"], from_frame=Frame.F_SCAN, to_frame=Frame.F_ANAT
        )
        anat = MeshArrays.create(frame.apply_points(scan_mm.V), scan_mm.F, frame=Frame.F_ANAT)

        close_params = {k: p[k] for k in ("base_point", "base_normal", "extension_mm", "max_pairs")}
        closed = run(
            REGISTRY,
            "positive.close_base",
            1,
            {"mesh": anat},
            close_params,
            validate=validate_params,
            image_digest=image_digest,
        )
        ops.append(
            {
                "seq": 2,
                "type": "positive.close_base",
                "op_version": 1,
                "params": close_params,
                "report": dict(closed.report),
            }
        )
        if closed.status is not OpStatus.OK:
            return reject(closed.reason_code or "VALIDITY_FAILED", {"operations": ops})
        positive = closed.outputs["mesh"]
        lod = display_lod(positive, target_faces=p["display_faces"])
        params_doc = parameter_document(
            cleanup_ops=[{k: ops[0][k] for k in ("type", "op_version", "params")}],
            frame_id=p["frame_id"],
            frame_matrix=frame.as_row_major(),
            design_ops=[
                {
                    "type": "positive.close_base",
                    "op_version": 1,
                    "params": close_params,
                    "enabled": True,
                }
            ],
            template_ref=None,
            config_version=p["config_version"],
        )
        report = {
            "format": detected.format.value,
            "geometry_sha256": mesh_geometry_sha256(positive),
            "params_sha256": params_sha256(params_doc),
            "frame_matrix": frame.as_row_major(),
            "operations": ops,
            "faces": {"scan_mm": scan_mm.n_faces, "positive": positive.n_faces},
            "display_lod": {
                "faces": lod.mesh.n_faces,
                "vertices": lod.mesh.n_vertices,
                "source_faces": lod.source_faces,
                "decimated": lod.decimated,
                "target_faces": p["display_faces"],
            },
        }
        return _stamp(
            image_digest,
            "wsk.prepare",
            OpStatus.OK,
            report=report,
            outputs={
                "scan_original": imported.mesh,
                "scan_mm": scan_mm,
                "positive": positive,
                "display_lod": lod.mesh,
            },
        )

    return handle


def export_handler(image_digest: str) -> Callable[[Mapping[str, Any]], OpResult | JobOutput]:
    def reject(code: str, report: Mapping[str, Any] | None = None) -> OpResult:
        return _stamp(image_digest, "wsk.export", OpStatus.REJECTED, reason=code, report=report)

    def handle(payload: Mapping[str, Any]) -> OpResult | JobOutput:
        p = payload["params"]
        positive = decode_mesh(_input(payload))
        export_frame = RigidTransform.create(
            p["export_frame_matrix"], from_frame=Frame.F_ANAT, to_frame=Frame.F_EXPORT
        )
        mesh = MeshArrays.create(
            export_frame.apply_points(positive.V), positive.F, frame=Frame.F_EXPORT
        )
        h = p["header"]
        stl = write_binary_stl(mesh, stl_header(h["build"], h["design_ref"], h["version"]))
        check = compare_export(stl.data, mesh, recorded_sha256=stl.sha256)
        if not check.passed:
            return reject("REIMPORT_FAILED", {"reimport_check": check.as_json()})
        reimport = {k: v for k, v in check.as_json().items() if k != "sha_equal"}
        m = p["manifest"]
        manifest = build_manifest(
            case_id=m["case_id"],
            design_version_id=m["design_version_id"],
            design_version_number=m["design_version_number"],
            stl_name=m["stl_name"],
            stl=stl.data,
            frame_matrix=export_frame.as_row_major(),
            frame_definition_ref=m["frame_definition_ref"],
            config_version=m["config_version"],
            source_scan_sha256=m["source_scan_sha256"],
            operations=m["operations"],
            template_ref=None,
            approval=m["approval"],
            reimport_check=reimport,
            index_values=[],
            software_build=m["software_build"],
            created_at_utc=m["created_at_utc"],
            intended_use_statement=m["intended_use_statement"],
        )
        if manifest.data is None:
            return reject(
                manifest.reason_code or "MANIFEST_INCOMPLETE", {"detail": manifest.detail}
            )
        report = {
            "stl_sha256": stl.sha256,
            "manifest_sha256": manifest.sha256,
            "triangles": stl.n_triangles,
            "reimport_check": check.as_json(),
            "export_frame_matrix": export_frame.as_row_major(),
        }
        result = _stamp(image_digest, "wsk.export", OpStatus.OK, report=report)
        return JobOutput(
            result,
            {
                "export_stl": ("stl-binary", stl.data),
                "manifest": ("jude-manifest/0.1", manifest.data),
            },
        )

    return handle
