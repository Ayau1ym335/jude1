"""UT-FN-CAS-05: secondary-use levels (TSK-CAS-05-B; DATA-14).

The changes run on Postgres: tests/integration/test_cas_secondary_use_db.py.
"""

import pytest

from jude_api.domain.cas.consent import SCOPES
from jude_api.domain.cas.secondary_use import LEVELS, permits, required_scopes
from jude_api.platform.authz import matrix


def test_levels_are_ordered_and_named_as_the_consent_scopes() -> None:
    assert LEVELS == ("not_permitted", "internal_qa", "model_development", "external_sharing")
    assert set(LEVELS[1:]) <= set(SCOPES)  # every level above not_permitted is a consent scope


@pytest.mark.parametrize(
    ("level", "scopes"),
    [("not_permitted", ()), ("internal_qa", ("internal_qa",)),
     ("model_development", ("internal_qa", "model_development")),
     ("external_sharing", ("internal_qa", "model_development", "external_sharing"))],
)  # fmt: skip
def test_a_level_relies_on_itself_and_every_use_below(level: str, scopes: tuple[str, ...]) -> None:
    assert required_scopes(level) == scopes


def test_the_dataset_filter_includes_a_scan_at_or_above_the_required_level() -> None:
    for i, level in enumerate(LEVELS):
        for j, required in enumerate(LEVELS):
            assert permits(level, required) is (i >= j)


def test_only_clinic_admins_set_the_level() -> None:
    assert matrix().allowed("clinic_admin", "FN-CAS-05")
    assert not matrix().allowed("technician", "FN-CAS-05")
