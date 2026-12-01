"""Fixed-order linear algebra (TD-19, X-08 §6.3) and the guard that keeps BLAS out of hashes.

The helpers must equal the written-out IEEE arithmetic bit for bit: the same sums as Python
floats compute them. Kernel source may use BLAS-backed calls (``@``, ``dot``, ``einsum``,
``matmul``, ``linalg.det/svd/inv/solve``) only on a line marked ``# blas-ok: <reason>``,
which is reserved for values that are never hashed or stored.
"""

from pathlib import Path
import re
import tokenize

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np

from jude_kernel.core import Frame
from jude_kernel.k03_frames import RigidTransform
from jude_kernel.shared.exact_order import apply3, dot3, matmul, rowdot3

SRC = Path(__file__).resolve().parents[1] / "src" / "jude_kernel"
# matched on code tokens joined by single spaces, hence the \s* around the dots
BLAS = re.compile(r"(\S\s@\s\S|np\s*\.\s*(dot|matmul|einsum|tensordot)\b|\beinsum\b|"
                  r"np\s*\.\s*linalg\s*\.\s*(det|svd|inv|solve|eig|lstsq)\b)")  # fmt: skip
x = st.floats(-1e6, 1e6, allow_nan=False)
vec = st.tuples(x, x, x)


def code_lines(path: Path) -> dict[int, str]:
    """Each line's code tokens only: strings, docstrings and comments are left out."""
    out: dict[int, list[str]] = {}
    with path.open("rb") as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type in (tokenize.STRING, tokenize.COMMENT, tokenize.ENCODING):
                continue
            out.setdefault(tok.start[0], []).append(tok.string)
    return {n: " ".join(parts) for n, parts in out.items()}


def test_no_blas_in_kernel_source_outside_marked_lines() -> None:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8").splitlines()
        for n, code in code_lines(path).items():
            if BLAS.search(code) and "# blas-ok:" not in text[n - 1]:
                found.append(f"{path.relative_to(SRC)}:{n}: {text[n - 1].strip()}")
    assert found == []


def test_the_guard_sees_matmul_and_ignores_decorators() -> None:
    assert BLAS.search("y = a @ b") and BLAS.search("np . einsum ( a , b )")
    assert BLAS.search("np . linalg . det ( r )") and BLAS.search("np.dot(a, b)")
    assert not BLAS.search("@kernel_jit") and not BLAS.search("    @property")


@settings(max_examples=200, deadline=None)
@given(st.lists(vec, min_size=1, max_size=20), vec, st.lists(vec, min_size=3, max_size=3), vec)
def test_property_helpers_equal_the_written_out_arithmetic(
    pts: list[tuple[float, float, float]], n: tuple[float, float, float],
    r: list[tuple[float, float, float]], t: tuple[float, float, float],
) -> None:  # fmt: skip
    p = np.array(pts)
    assert dot3(p, n).tolist() == [a * n[0] + b * n[1] + c * n[2] for a, b, c in pts]
    assert rowdot3(p, p).tolist() == [a * a + b * b + c * c for a, b, c in pts]
    want = [[(a * r[i][0] + b * r[i][1] + c * r[i][2]) + t[i] for i in range(3)]
            for a, b, c in pts]  # fmt: skip
    assert apply3(p, r, t).tolist() == want
    m = [[float(v) for v in row] for row in r]
    prod = [[(m[i][0] * m[0][j] + m[i][1] * m[1][j]) + m[i][2] * m[2][j] for j in range(3)]
            for i in range(3)]  # fmt: skip
    assert matmul(m, m).tolist() == prod


def test_transform_uses_the_fixed_order() -> None:
    c, s = np.cos(0.3), np.sin(0.3)
    tr = RigidTransform.create([[c, -s, 0, 1.5], [s, c, 0, -2.0], [0, 0, 1, 0.25], [0, 0, 0, 1]],
                               from_frame=Frame.F_SCAN, to_frame=Frame.F_ANAT)  # fmt: skip
    p = np.array([[10.0, 20.0, 30.0], [-7.5, 0.125, 3.0]])
    assert np.array_equal(tr.apply_points(p), apply3(p, tr.rotation, tr.translation))
    assert tr.apply_points(np.zeros((0, 3))).shape == (0, 3)
