"""UT-FN-CAS-04: consent scopes and route wiring (TSK-CAS-04-B; SEC-12).

The scope values are exactly those enumerated by FN-CAS-04. Recording, history and the upload
gate run on Postgres: tests/integration/test_cas_consent_db.py.
"""

from typing import Any

from fastapi.routing import APIRoute
import pytest

from jude_api.domain.cas import consent
from jude_api.domain.cas.routes import ConsentRequest, router
from jude_api.platform.authz import ActionCheck, matrix
from jude_api.platform.errors import ApiError


def test_completion_criterion_scope_values_exactly_as_enumerated() -> None:
    assert consent.SCOPES == ("care", "internal_qa", "model_development", "external_sharing")
    schema = ConsentRequest.model_json_schema()["properties"]["scopes"]
    assert schema["items"]["enum"] == list(consent.SCOPES) and schema["uniqueItems"] is True


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        (["care"], ["care"]),
        (["external_sharing", "care"], ["care", "external_sharing"]),  # enumeration order
        (list(reversed(consent.SCOPES)), list(consent.SCOPES)),
        (["internal_qa"], ["internal_qa"]),  # allowed, but not upload-eligible
    ],
)
def test_valid_scopes_are_kept_in_enumeration_order(given: list[str], stored: list[str]) -> None:
    assert consent.check_scopes(given) == stored


@pytest.mark.parametrize(
    ("given", "pointers"),
    [
        ([], ["/scopes"]),
        (["treatment"], ["/scopes/0"]),
        (["care", "Care"], ["/scopes/1"]),  # case matters: values exactly as enumerated
        (["care", "care"], ["/scopes/1"]),  # each scope named once
        (["care", 1, None, "research"], ["/scopes/1", "/scopes/2", "/scopes/3"]),
    ],
)
def test_bad_scopes_are_invalid_scope(given: list[Any], pointers: list[str]) -> None:
    with pytest.raises(ApiError) as err:
        consent.check_scopes(given)
    assert err.value.code == "INVALID_SCOPE" and err.value.http_status == 422
    assert [g.detail for g in err.value.gates] == pointers


def _actions(route: APIRoute) -> set[str]:
    found: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if isinstance(dep.call, ActionCheck):
            found.add(dep.call.action)
        stack.extend(dep.dependencies)
    return found


def test_only_the_clinic_admin_records_and_both_roles_read() -> None:
    routes = {(m, r.path): r for r in router.routes if isinstance(r, APIRoute)
              for m in r.methods or ()}  # fmt: skip
    path = "/api/v1/cases/{case_id}/consent-ref"
    assert _actions(routes[("PUT", path)]) == {"FN-CAS-04"}
    assert _actions(routes[("GET", path)]) == {"FN-CAS-02"}
    assert matrix().allowed("clinic_admin", "FN-CAS-04")
    assert not matrix().allowed("technician", "FN-CAS-04")
