"""UT-FN-UIX-02 (worker side) / UT-FN-JOB-02: job blob I/O and the display.lod.v1 handler
(TSK-UIX-02-B).

- inputs are loaded and verified before the handler runs; a missing or corrupted one is
  reported, never handed to the handler;
- outputs are encoded in the handler's process: display_only meshes as jude-mesh/1, others as
  jude-arr/1, byte-identical for identical geometry;
- display.lod.v1: the budget is never defaulted; a LOD of N faces has at most N faces; a mesh
  within the budget is not decimated; the output is display_only and can never be kernel
  input again (INV-10).
"""

from collections.abc import Mapping
import hashlib
from typing import Any

import numpy as np
import pytest

from jude_fixtures.geometry import icosphere
from jude_kernel.core import Frame, KernelContractError, MeshArrays, decode_mesh, encode_mesh
from jude_kernel.k06_ops.display_lod import decode_display_mesh, display_lod
from jude_platform.blobs import BlobIntegrityError, BlobNotFoundError, Bucket, FilesystemBlobStore
from jude_worker.jobs.blob_io import (
    DISPLAY_SCALAR,
    FORMAT_ARR,
    FORMAT_MESH,
    INPUT_BLOBS,
    InputBlobMissingError,
    encode_output,
    load_inputs,
    store_outputs,
)
from jude_worker.jobs.executor import InlineExecutor, outcome_of
from jude_worker.jobs.handlers import DISPLAY_LOD, display_lod_handler, make_handlers

DIGEST = "sha256:" + "ab" * 32


def sphere(level: int = 3) -> MeshArrays:
    v, f = icosphere(level, 75.0)
    return MeshArrays.create(v, f, frame=Frame.F_ANAT)


class DictStore:
    """In-memory IF-04 store with switchable faults."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.buckets: dict[str, str] = {}
        self.corrupt: set[str] = set()

    def put(self, data: Any, *, bucket: Bucket) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.objects.setdefault(sha, bytes(data))
        self.buckets.setdefault(sha, bucket)
        return sha

    def exists(self, sha: str) -> bool:
        return sha in self.objects

    def get(self, sha: str) -> bytes:
        if sha not in self.objects:
            raise BlobNotFoundError(sha)
        if sha in self.corrupt:
            raise BlobIntegrityError(sha)
        return self.objects[sha]


def job(store: DictStore, mesh: MeshArrays, params: Mapping[str, Any]) -> Mapping[str, Any]:
    sha = store.put(encode_mesh(mesh), bucket="artifacts")
    return load_inputs(store, {"inputs": [sha], "params": dict(params)})


# --- blob I/O ------------------------------------------------------------------------------------


def test_inputs_are_loaded_verified_and_read_only(tmp_path: Any) -> None:
    store = FilesystemBlobStore(tmp_path)
    a, b = store.put(b"first input", bucket="scans"), store.put(b"second input", bucket="scans")
    payload = {"inputs": [a, b, a], "params": {}}
    loaded = load_inputs(store, payload)
    assert dict(loaded[INPUT_BLOBS]) == {a: b"first input", b: b"second input"}
    assert loaded["inputs"] == [a, b, a] and INPUT_BLOBS not in payload  # payload untouched
    with pytest.raises(TypeError):
        loaded[INPUT_BLOBS][a] = b"x"
    assert dict(load_inputs(store, {"params": {}})[INPUT_BLOBS]) == {}  # no inputs at all


def test_missing_or_corrupted_input_never_reaches_the_handler() -> None:
    store = DictStore()
    sha = store.put(b"stored", bucket="artifacts")
    with pytest.raises(InputBlobMissingError):
        load_inputs(store, {"inputs": ["f" * 64]})
    store.corrupt.add(sha)
    with pytest.raises(InputBlobMissingError):
        load_inputs(store, {"inputs": [sha]})


def test_outputs_are_encoded_by_kind_and_stored_content_addressed() -> None:
    mesh = sphere(2)
    fmt, data = encode_output(mesh)
    assert fmt == FORMAT_ARR and data == encode_mesh(mesh) and encode_output(mesh)[1] == data
    lod = display_lod(mesh, target_faces=10_000).mesh
    fmt2, data2 = encode_output(lod)
    pos, faces, scalar = decode_display_mesh(data2)
    assert fmt2 == FORMAT_MESH and scalar is None
    assert faces.shape == (lod.n_faces, 3) and np.array_equal(pos, lod.V.astype(np.float32))
    with_field = MeshArrays.create(lod.V, lod.F, frame=Frame.F_ANAT, display_only=True,
                                   vertex_attrs={DISPLAY_SCALAR: lod.V[:, 2].copy()})  # fmt: skip
    carried = decode_display_mesh(encode_output(with_field)[1])[2]
    assert carried is not None and np.array_equal(carried, lod.V[:, 2].astype(np.float32))
    store = DictStore()
    out = store_outputs(store, {"b": (fmt2, data2), "a": (fmt, data)})
    assert list(out) == ["a", "b"]
    assert out["b"] == {"sha256": hashlib.sha256(data2).hexdigest(), "format": FORMAT_MESH,
                        "size_bytes": len(data2)}  # fmt: skip
    assert store.objects[out["a"]["sha256"]] == data


def test_outcome_carries_the_encoded_outputs_of_an_ok_result_only() -> None:
    store = DictStore()
    handle = display_lod_handler(DIGEST)
    ok = outcome_of(handle(job(store, sphere(3), {"target_faces": 500})), "cid-1")
    assert ok.kind == "ok" and list(ok.blobs) == ["display_lod"]
    assert ok.blobs["display_lod"][0] == FORMAT_MESH
    assert ok.envelope is not None and ok.envelope["output_names"] == ["display_lod"]
    rejected = outcome_of(handle(job(store, sphere(1), {})), "cid-2")
    assert (rejected.kind, rejected.code, dict(rejected.blobs)) == ("rejected", "PARAM_NOT_SET", {})


# --- display.lod.v1 ------------------------------------------------------------------------------


@pytest.mark.parametrize("target", [500, 1_000, 2_000, 5_119])
def test_lod_of_n_faces_has_at_most_n_faces(target: int) -> None:
    store = DictStore()
    result = display_lod_handler(DIGEST)(job(store, sphere(4), {"target_faces": target}))
    assert result.status.value == "ok"
    lod = result.outputs["display_lod"]
    assert lod.display_only and lod.frame is Frame.F_ANAT
    assert 0 < lod.n_faces <= target
    assert result.report == {"source_sha256": next(iter(store.objects)), "source_faces": 5_120,
                             "faces": lod.n_faces, "vertices": lod.n_vertices,
                             "decimated": True, "target_faces": target,
                             "frame": "F_anat"}  # fmt: skip
    assert (result.op_type, result.op_version, result.image_digest) == ("display.lod", 1, DIGEST)
    assert result.lib_versions["fast-simplification"] == "0.2.0"


def test_mesh_within_the_budget_is_not_decimated() -> None:
    store = DictStore()
    mesh = sphere(2)  # 320 faces
    for target in (320, 10_000):
        result = display_lod_handler(DIGEST)(job(store, mesh, {"target_faces": target}))
        lod = result.outputs["display_lod"]
        assert result.report["decimated"] is False
        assert np.array_equal(lod.V, mesh.V) and np.array_equal(lod.F, mesh.F)


def test_lod_bytes_are_deterministic() -> None:
    handle = display_lod_handler(DIGEST)
    runs = {outcome_of(handle(job(DictStore(), sphere(4), {"target_faces": 1_000})), "c")
            .blobs["display_lod"][1] for _ in range(3)}  # fmt: skip
    assert len(runs) == 1


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({}, "PARAM_NOT_SET"),  # never defaulted (PM-10 is TBD)
        ({"target_faces": 0}, "PARAM_INVALID"),
        ({"target_faces": -5}, "PARAM_INVALID"),
        ({"target_faces": True}, "PARAM_INVALID"),
        ({"target_faces": 1.5}, "PARAM_INVALID"),
        ({"target_faces": "1000"}, "PARAM_INVALID"),
    ],
)
def test_budget_is_required_and_validated(params: dict[str, Any], code: str) -> None:
    result = display_lod_handler(DIGEST)(job(DictStore(), sphere(1), params))
    assert (result.status.value, result.reason_code, dict(result.outputs)) == ("rejected", code, {})


def test_empty_source_is_rejected() -> None:
    empty = MeshArrays.create(np.zeros((0, 3)), np.zeros((0, 3), np.int64), frame=Frame.F_SCAN)
    result = display_lod_handler(DIGEST)(job(DictStore(), empty, {"target_faces": 10}))
    assert (result.status.value, result.reason_code) == ("rejected", "OP_REJECTED_EMPTY")


def test_lod_is_never_kernel_input_again() -> None:  # INV-10
    store = DictStore()
    lod = display_lod_handler(DIGEST)(job(store, sphere(3), {"target_faces": 300}))
    mesh = lod.outputs["display_lod"]
    with pytest.raises(KernelContractError):  # a display_only mesh is refused as a source
        display_lod_handler(DIGEST)(job(store, mesh, {"target_faces": 100}))
    _, data = encode_output(mesh)  # and its jude-mesh/1 bytes are not a jude-arr mesh
    with pytest.raises(Exception, match=r"(?i)jarr|magic|format|container"):
        decode_mesh(data)


def test_registry_and_inline_executor_run_it() -> None:
    handlers = make_handlers(DIGEST)
    assert list(handlers) == [DISPLAY_LOD, "scan.parse.v1", "scan.to_mm.v1", "scan.integrity.v1",
                              "scan.gate.v1",
                              "scan.size_check.v1", "scan.cleanup.v1", "uix.select.v1"]  # fmt: skip
    out = InlineExecutor().run(handlers[DISPLAY_LOD],
                               job(DictStore(), sphere(3), {"target_faces": 400}), "cid",
                               lambda: True)  # fmt: skip
    assert out.kind == "ok" and out.envelope is not None
    assert out.envelope["report"]["faces"] <= 400


def test_outputs_go_to_the_bucket_of_their_format() -> None:
    # XC-FND-08: meshes are artifacts; the export STL and manifest are exports (DS-19)
    store = DictStore()
    out = store_outputs(store, {
        "positive": (FORMAT_ARR, b"arr"), "display_lod": (FORMAT_MESH, b"mesh"),
        "export_stl": ("stl-binary", b"stl"), "manifest": ("jude-manifest/0.1", b"{}"),
    })  # fmt: skip
    where = {name: store.buckets[entry["sha256"]] for name, entry in out.items()}
    assert where == {"display_lod": "artifacts", "export_stl": "exports",
                     "manifest": "exports", "positive": "artifacts"}  # fmt: skip


def test_an_output_format_without_a_bucket_is_refused() -> None:
    store = DictStore()
    with pytest.raises(ValueError, match="no bucket"):
        store_outputs(store, {"report": ("application/pdf", b"%PDF")})
    assert store.objects == {}  # nothing stored before the refusal
