"""UT-FN-CAS-01: case ID, clinic reference and warning rules (TSK-CAS-01-B; FR-001, DATA-10).

Creation on Postgres (unique ID, event, duplicate warning, schema without identity fields):
tests/integration/test_cas_cases_db.py.
"""

import re

from hypothesis import given
from hypothesis import strategies as st
import pytest

from jude_api.domain.cas.cases import (
    CLINIC_REF_MAX,
    CROCKFORD,
    check_clinic_ref,
    encode_case_id,
    new_case_id,
)
from jude_api.platform.authz import matrix
from jude_api.platform.errors import ApiError, warning_body

CASE_ID = re.compile(r"^J-[0-9A-HJKMNP-TV-Z]{8}$")  # the column CHECK of clinical."case"


def decode(case_id: str) -> int:
    number = 0
    for ch in case_id[2:]:
        number = number * 32 + CROCKFORD.index(ch)
    return number


def test_crockford_alphabet_has_no_ambiguous_letters() -> None:
    assert len(CROCKFORD) == len(set(CROCKFORD)) == 32
    assert not set("ILOU") & set(CROCKFORD)


@pytest.mark.parametrize(
    ("number", "case_id"),
    [(0, "J-00000000"), (31, "J-0000000Z"), (32, "J-00000010"), ((1 << 40) - 1, "J-ZZZZZZZZ")],
)
def test_known_encodings(number: int, case_id: str) -> None:
    assert encode_case_id(number) == case_id


@given(st.integers(min_value=0, max_value=(1 << 40) - 1))
def test_every_40_bit_number_is_a_distinct_valid_case_id(number: int) -> None:
    case_id = encode_case_id(number)
    assert CASE_ID.fullmatch(case_id)
    assert decode(case_id) == number  # a bijection: distinct numbers, distinct IDs


@pytest.mark.parametrize("bad", [-1, 1 << 40])
def test_numbers_outside_40_bits_are_refused(bad: int) -> None:
    with pytest.raises(ValueError, match="40 bits"):
        encode_case_id(bad)


def test_new_ids_are_random_and_valid() -> None:
    ids = {new_case_id() for _ in range(200)}
    assert len(ids) == 200 and all(CASE_ID.fullmatch(i) for i in ids)


def test_clinic_ref_up_to_64_characters_is_kept_verbatim() -> None:
    assert check_clinic_ref(None) is None
    assert check_clinic_ref("   ") is None  # blank is no reference
    ref = "Ж" * CLINIC_REF_MAX  # characters, not bytes
    assert check_clinic_ref(ref) == ref
    assert check_clinic_ref(" A-17 ") == " A-17 "


def test_clinic_ref_over_64_characters_is_field_too_long() -> None:
    with pytest.raises(ApiError) as err:
        check_clinic_ref("x" * (CLINIC_REF_MAX + 1))
    assert err.value.code == "FIELD_TOO_LONG" and err.value.http_status == 422
    assert [g.detail for g in err.value.gates] == ["/clinic_ref"]


def test_duplicate_clinic_ref_is_a_warning_with_its_message() -> None:
    body = warning_body("DUPLICATE_CLINIC_REF")
    assert body["code"] == "DUPLICATE_CLINIC_REF" and body["message_ru"]
    with pytest.raises(ValueError, match="not a warning"):
        warning_body("FIELD_TOO_LONG")
    with pytest.raises(KeyError):
        warning_body("NO_SUCH_CODE")


def test_only_the_clinic_admin_creates_cases() -> None:
    assert matrix().allowed("clinic_admin", "FN-CAS-01")
    assert not matrix().allowed("technician", "FN-CAS-01")
