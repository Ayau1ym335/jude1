"""Small linear algebra with a fixed operation order (TD-19, ADR-010, X-08 §6.3).

numpy's ``@`` / ``dot`` / ``einsum`` hand products to BLAS. The bundled OpenBLAS picks its
compute kernel by CPU at run time (``DYNAMIC_ARCH``, X-08 finding 4). Different kernels may fuse
multiply-adds or sum in a different order, so the same product can differ in its last bits
between hosts. Any value that enters a geometry hash, a stored record or a measurement is
therefore computed here instead:
- only elementwise numpy ufuncs (``*``, ``+``), each one correctly rounded IEEE arithmetic;
- in a fixed, written-out order: x₀·a + x₁·b + x₂·c, left to right.

The results are bit-identical on every host and every CPU.
"""

from typing import Any

import numpy as np
from numpy.typing import NDArray


def dot3(p: Any, n: Any) -> NDArray[np.float64]:
    """Row-wise p · n for p (k, 3) and one vector n (3,): (p₀n₀ + p₁n₁) + p₂n₂."""
    a = np.asarray(p, dtype=np.float64)
    v = np.asarray(n, dtype=np.float64)
    out: NDArray[np.float64] = a[..., 0] * v[0] + a[..., 1] * v[1] + a[..., 2] * v[2]
    return out


def rowdot3(p: Any, q: Any) -> NDArray[np.float64]:
    """Row-wise p_i · q_i for two (k, 3) arrays, in the same order as ``dot3``."""
    a = np.asarray(p, dtype=np.float64)
    b = np.asarray(q, dtype=np.float64)
    out: NDArray[np.float64] = a[..., 0] * b[..., 0] + a[..., 1] * b[..., 1] + a[..., 2] * b[..., 2]
    return out


def apply3(p: Any, r: Any, t: Any = None) -> NDArray[np.float64]:
    """Rows of p (k, 3) mapped by x' = R x (+ t), each component in the order of ``dot3``."""
    a = np.asarray(p, dtype=np.float64)
    m = np.asarray(r, dtype=np.float64)
    cols = [a[:, 0] * m[i, 0] + a[:, 1] * m[i, 1] + a[:, 2] * m[i, 2] for i in range(3)]
    out = np.stack(cols, axis=1) if a.shape[0] else np.zeros((0, 3))
    if t is not None:
        out = out + np.asarray(t, dtype=np.float64)
    result: NDArray[np.float64] = out
    return result


def matmul(a: Any, b: Any) -> NDArray[np.float64]:
    """Square matrix product (n x n, small) with each entry summed left to right."""
    x = np.asarray(a, dtype=np.float64)
    y = np.asarray(b, dtype=np.float64)
    n = x.shape[0]
    out = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            s = x[i, 0] * y[0, j]
            for k in range(1, n):
                s = s + x[i, k] * y[k, j]
            out[i, j] = s
    return out
