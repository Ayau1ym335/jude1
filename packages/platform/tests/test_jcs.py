"""The platform's RFC 8785 JCS (ALG-55) equals the kernel's, byte for byte (TSK-CFG-02-B).

The API uses ``jude_platform.jcs`` for configuration diff hashes; the kernel uses its own copy
for params hashes. The RFC vectors run against the platform copy, and a property compares the
two on random JSON values, so a fix in one that is missing in the other fails here.
"""

import math
import struct
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
import pytest

from jude_kernel.k08_replay import jcs as kernel_jcs
from jude_platform import jcs

# RFC 8785 Appendix B (the same list as packages/kernel/tests/test_k08_params_hash.py)
APPENDIX_B = [
    ("0000000000000000", "0"),
    ("8000000000000000", "0"),
    ("0000000000000001", "5e-324"),
    ("8000000000000001", "-5e-324"),
    ("7fefffffffffffff", "1.7976931348623157e+308"),
    ("ffefffffffffffff", "-1.7976931348623157e+308"),
    ("4340000000000000", "9007199254740992"),
    ("c340000000000000", "-9007199254740992"),
    ("4430000000000000", "295147905179352830000"),
    ("44b52d02c7e14af5", "9.999999999999997e+22"),
    ("44b52d02c7e14af6", "1e+23"),
    ("44b52d02c7e14af7", "1.0000000000000001e+23"),
    ("444b1ae4d6e2ef4e", "999999999999999700000"),
    ("444b1ae4d6e2ef4f", "999999999999999900000"),
    ("444b1ae4d6e2ef50", "1e+21"),
    ("3eb0c6f7a0b5ed8c", "9.999999999999997e-7"),
    ("3eb0c6f7a0b5ed8d", "0.000001"),
    ("41b3de4355555553", "333333333.3333332"),
    ("41b3de4355555554", "333333333.33333325"),
    ("41b3de4355555555", "333333333.3333333"),
    ("41b3de4355555556", "333333333.3333334"),
    ("41b3de4355555557", "333333333.33333343"),
    ("becbf647612f3696", "-0.0000033333333333333333"),
    ("43143ff3c1cb0959", "1424953923781206.2"),
]


@pytest.mark.parametrize(("bits", "text"), APPENDIX_B)
def test_rfc8785_appendix_b_numbers(bits: str, text: str) -> None:
    x = struct.unpack(">d", bytes.fromhex(bits))[0]
    if math.isnan(x) or math.isinf(x):
        with pytest.raises(ValueError):
            jcs.jcs_bytes(x)
    else:
        assert jcs.jcs_bytes(x).decode() == text


def test_rfc8785_key_order_uses_utf16_code_units() -> None:
    keys = ["€", "\r", "דּ", "1", "\U0001f600", "\u0080", "ö"]
    doc = jcs.parse_json(jcs.jcs_bytes({k: 0 for k in keys}).decode())
    assert list(doc) == ["\r", "1", "\u0080", "ö", "€", "\U0001f600", "דּ"]


def test_refusals_are_value_errors() -> None:
    for bad in (float("nan"), 2**53 + 1, {1: 2}, "\ud800"):
        with pytest.raises(ValueError):
            jcs.jcs_bytes(bad)


json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**53), 2**53)
    | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=8),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=6), inner,
                                                                max_size=4),
    max_leaves=20,
)  # fmt: skip


@settings(max_examples=400, deadline=None)
@given(json_values)
def test_property_platform_and_kernel_give_the_same_bytes(value: Any) -> None:
    try:
        expected = kernel_jcs.jcs_bytes(value)
    except Exception:  # the kernel refuses (a lone surrogate): the platform must too
        with pytest.raises(ValueError):
            jcs.jcs_bytes(value)
        return
    assert jcs.jcs_bytes(value) == expected
