"""FN-KOP-13 Post-operation guard (ALG-50, ALG-11; SAF-09, FR-080, SAF-10; IDR-18, TD-05).

Runs after every design op inside the kernel. It rejects an op whose output is not finite,
creates a self-intersection, flips a face, or moves the surface against the sign the op
promised. It never repairs: a rejected op leaves the last valid geometry (SAF-09).

**What is compared.** The op's input mesh and its output mesh. The output keeps the input's
faces in order (``F_out[:m_in] == F_in``) and may append new faces; new vertices may be
appended. A vertex is **moved** when its coordinates differ bitwise, or it is new. The
**affected faces** are those with a moved vertex, plus the new faces. A zero-move op passes
without testing.

**Checks**, in this order (the first failure is the reason code):

1. **NON_FINITE:** every output coordinate is finite.
2. **SELF_INTERSECTION_CREATED:** the intersecting pairs that involve an affected face
   (FN-KVL-05 incremental mode; an op that moves every vertex gets the full test) must not
   exceed those of the same faces in the input. A test over its work budget cannot vouch for
   the op: it is rejected with SELF_INTERSECTION_TIMEOUT.
3. **FACE_FLIPPED:** for every affected face that existed in the input with a non-zero
   normal, n_f · n_f' must be > 0, where n = (b - a) x (c - a). A face that collapses to zero
   area counts as flipped. The sign is exact (IDR-18: threshold 0 with an exact fallback):
   the float product decides when it exceeds a forward error bound, and otherwise the product
   is computed in rationals.
4. **SIGN_CHECK_FAILED** (only for ops with a signed magnitude, ``expected_sign`` ±1, over the
   ``plateau`` vertices): the mean of n̂_v · (v' - v) must be non-zero with that sign (RG-03,
   SAF-10). n̂_v is the area-weighted vertex normal of the input mesh.

The result reports the moved vertices, affected faces, pair counts, flipped faces (with up to
100 samples) and the mean displacement, so a rejection always says why.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
import math
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from jude_kernel.core.errors import KernelContractError
from jude_kernel.core.mesh import MeshArrays
from jude_kernel.core.result import OpOutcome
from jude_kernel.k02_validate.self_intersection import self_intersections

NON_FINITE: Final = "NON_FINITE"
SELF_INTERSECTION_CREATED: Final = "SELF_INTERSECTION_CREATED"
SELF_INTERSECTION_TIMEOUT: Final = "SELF_INTERSECTION_TIMEOUT"
FACE_FLIPPED: Final = "FACE_FLIPPED"
SIGN_CHECK_FAILED: Final = "SIGN_CHECK_FAILED"
MAX_SAMPLES: Final = 100
# Forward error bound of the float product (n · n'): each normal component is a difference of
# two products of rounded differences, and the dot product sums three such products. 16 unit
# roundoffs bound that comfortably; inside the bound the sign is computed exactly.
_FILTER: Final = 16.0 * np.finfo(np.float64).eps


@dataclass(frozen=True)
class GuardReport:
    passed: bool
    reason_code: str | None
    details: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {"passed": self.passed, "reason_code": self.reason_code, **self.details}


def _normals(v: NDArray[np.float64], f: NDArray[np.int64]) -> tuple[Any, Any]:
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    u, w = b - a, c - a
    n = np.cross(u, w)
    bound = np.stack([np.abs(u[:, 1] * w[:, 2]) + np.abs(u[:, 2] * w[:, 1]),
                      np.abs(u[:, 2] * w[:, 0]) + np.abs(u[:, 0] * w[:, 2]),
                      np.abs(u[:, 0] * w[:, 1]) + np.abs(u[:, 1] * w[:, 0])], axis=1)  # fmt: skip
    return n, bound


def _exact_dot(v0: NDArray[np.float64], v1: NDArray[np.float64], tri: Sequence[int]) -> int:
    """Sign of n · n' in rationals for one face (the corners as stored, exactly)."""

    def normal(v: NDArray[np.float64]) -> tuple[Fraction, Fraction, Fraction]:
        a, b, c = ([Fraction(float(x)) for x in v[i]] for i in tri)
        u = [b[k] - a[k] for k in range(3)]
        w = [c[k] - a[k] for k in range(3)]
        return (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])

    p, q = normal(v0), normal(v1)
    d = p[0] * q[0] + p[1] * q[1] + p[2] * q[2]
    return (d > 0) - (d < 0)


def flipped_faces(
    v0: NDArray[np.float64], v1: NDArray[np.float64], f: NDArray[np.int64]
) -> NDArray[np.int64]:
    """Indices into ``f`` of faces whose normal turns by 90° or more (n · n' ≤ 0), exactly.

    Faces with a zero input normal have no orientation to lose and are not reported."""
    if f.shape[0] == 0:
        return np.zeros(0, np.int64)
    n0, b0 = _normals(v0, f)
    n1, b1 = _normals(v1, f)
    dot = np.einsum("ij,ij->i", n0, n1)  # blas-ok: float filter only, exact fallback below
    bound = _FILTER * np.einsum("ij,ij->i", b0, b1)  # blas-ok: error bound of the same product
    sign = np.sign(dot).astype(np.int64)
    unsure = np.flatnonzero(np.abs(dot) <= bound)
    for i in unsure.tolist():
        sign[i] = _exact_dot(v0, v1, f[i].tolist())
    zero_in = np.flatnonzero(~np.any(n0 != 0.0, axis=1))
    for i in zero_in.tolist():  # a float zero may still be a non-zero rational normal
        sign[i] = 1 if _exact_dot(v0, v0, f[i].tolist()) == 0 else sign[i]
    return np.flatnonzero(sign <= 0).astype(np.int64)


def vertex_normals(v: NDArray[np.float64], f: NDArray[np.int64]) -> NDArray[np.float64]:
    """Area-weighted unit vertex normals (zero where undefined), in a fixed summation order."""
    n, _ = _normals(v, f)
    acc = np.zeros_like(v)
    for k in range(3):
        np.add.at(acc, f[:, k], n)
    length = np.sqrt(np.einsum("ij,ij->i", acc, acc))  # blas-ok: per-row length
    out: NDArray[np.float64] = np.divide(acc, length[:, None], out=np.zeros_like(acc),
                                         where=length[:, None] > 0)  # fmt: skip
    return out


def _mesh_arrays(V: Any, F: Any, name: str) -> tuple[Any, Any]:  # noqa: N803 - DS-01
    v = np.asarray(V, dtype=np.float64)
    f = np.asarray(F)
    if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3:
        raise KernelContractError(f"{name}: V (n, 3) and F (m, 3) required")
    if f.size and (f.dtype.kind not in "iu" or int(f.min()) < 0 or int(f.max()) >= v.shape[0]):
        raise KernelContractError(f"{name}: F indices within 0..n-1 required")
    return v, f.astype(np.int64)


def post_op_guard(
    V_in: Any,  # noqa: N803 - DS-01
    F_in: Any,  # noqa: N803
    V_out: Any,  # noqa: N803
    F_out: Any,  # noqa: N803
    *,
    max_pairs: int,
    expected_sign: int | None = None,
    plateau: Any = None,
) -> GuardReport:
    """FN-KOP-13: is the op's output acceptable, given its input? Never repairs."""
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int) or max_pairs < 1:
        raise KernelContractError("max_pairs: the configured work budget is required (no default)")
    if expected_sign not in (None, 1, -1):
        raise KernelContractError("expected_sign: +1, -1 or None")
    if (expected_sign is None) != (plateau is None):
        raise KernelContractError("expected_sign and plateau go together")
    v0, f0 = _mesh_arrays(V_in, F_in, "input")
    v1 = np.asarray(V_out, dtype=np.float64)
    if v1.ndim != 2 or v1.shape[1] != 3 or v1.shape[0] < v0.shape[0]:
        raise KernelContractError("output: V (n', 3) with n' >= n required (vertices may be added)")
    finite = bool(np.all(np.isfinite(v1)))
    if not finite:
        bad = np.flatnonzero(~np.all(np.isfinite(v1), axis=1))
        return GuardReport(False, NON_FINITE, {"non_finite_vertices": int(bad.size),
                                               "samples": bad[:MAX_SAMPLES].tolist()})  # fmt: skip
    v1, f1 = _mesh_arrays(v1, F_out, "output")
    m0 = f0.shape[0]
    if f1.shape[0] < m0 or not np.array_equal(f1[:m0], f0):
        raise KernelContractError("output: the input faces must be kept in order (F_out[:m] == F)")

    n0 = v0.shape[0]
    moved = np.zeros(v1.shape[0], bool)
    moved[:n0] = np.any(v1[:n0].view(np.uint64) != v0.view(np.uint64), axis=1)  # bitwise
    moved[n0:] = True
    affected = np.flatnonzero(moved[f1].any(axis=1) | (np.arange(f1.shape[0]) >= m0))
    details: dict[str, Any] = {"moved_vertices": int(moved.sum()),
                               "affected_faces": int(affected.size)}  # fmt: skip
    if affected.size == 0:
        return GuardReport(True, None, details)

    # 2. self-intersections involving the affected faces: none may be created
    full = affected.size == f1.shape[0]
    after = self_intersections(v1, f1, max_pairs=max_pairs, faces=None if full else affected)
    old = affected[affected < m0]
    before = self_intersections(v0, f0, max_pairs=max_pairs,
                                faces=None if old.size == m0 else old)  # fmt: skip
    details.update({"pairs_before": before.count, "pairs_after": after.count,
                    "full_test": full})  # fmt: skip
    if after.count is None or before.count is None:
        return GuardReport(False, SELF_INTERSECTION_TIMEOUT, details)
    if after.count > before.count:
        details["samples"] = list(after.samples)
        return GuardReport(False, SELF_INTERSECTION_CREATED, details)

    # 3. no affected face may turn over or collapse (IDR-18: threshold 0, exact near 0)
    flips = old[flipped_faces(v0, v1, f0[old])]
    details["flipped_faces"] = int(flips.size)
    if flips.size:
        details["samples"] = flips[:MAX_SAMPLES].tolist()
        return GuardReport(False, FACE_FLIPPED, details)

    # 4. the displacement keeps the promised sign (RG-03, SAF-10)
    if expected_sign is not None:
        idx = np.asarray(plateau)
        if idx.ndim != 1 or idx.size == 0 or idx.dtype.kind not in "iu" or idx.min() < 0 \
                or idx.max() >= n0:  # fmt: skip
            raise KernelContractError("plateau: non-empty input vertex ids required")
        normals = vertex_normals(v0, f0)[idx]
        disp = v1[idx] - v0[idx]
        along = np.einsum("ij,ij->i", normals, disp)  # blas-ok: per-row dot, fsum below
        mean = math.fsum(float(x) for x in along) / idx.size
        details["mean_displacement_mm"] = mean
        if mean == 0.0 or (mean > 0) != (expected_sign > 0):
            return GuardReport(False, SIGN_CHECK_FAILED, details)
    return GuardReport(True, None, details)


def guard_outcome(
    mesh_in: MeshArrays,
    outcome: OpOutcome,
    *,
    output: str = "mesh",
    max_pairs: int,
    expected_sign: int | None = None,
    plateau: Any = None,
) -> OpOutcome:
    """Apply FN-KOP-13 to an op's outcome: the outcome itself if it passes, else a rejection
    with the guard report (and no output geometry, SAF-09)."""
    if outcome.reason_code is not None:
        return outcome
    out = outcome.outputs[output]
    report = post_op_guard(mesh_in.V, mesh_in.F, out.V, out.F, max_pairs=max_pairs,
                           expected_sign=expected_sign, plateau=plateau)  # fmt: skip
    if report.passed:
        return OpOutcome.ok(dict(outcome.outputs), {**outcome.report, "guard": report.as_json()})
    assert report.reason_code is not None  # noqa: S101 - a failed report names its reason
    return OpOutcome.rejected(report.reason_code, {**outcome.report, "guard": report.as_json()})
