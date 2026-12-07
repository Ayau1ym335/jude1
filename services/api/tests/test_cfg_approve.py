"""UT-FN-CFG-03: request rules and wiring of the second-person decision (TSK-CFG-03-B; FR-141).

The decision itself runs on Postgres: tests/integration/test_cfg_approve_db.py.
"""

from fastapi.routing import APIRoute
from pydantic import ValidationError
import pytest

from jude_api.domain.cfg.routes import DecisionRequest, router
from jude_api.platform.authz import ActionCheck, matrix


@pytest.mark.parametrize(
    ("body", "ok"),
    [
        ({"decision": "approve"}, True),
        ({"decision": "approve", "reason": "checked"}, True),
        ({"decision": "refuse", "reason": "not agreed"}, True),
        ({"decision": "refuse"}, False),  # a refusal needs a reason
        ({"decision": "refuse", "reason": " \t"}, False),
        ({"decision": "refuse", "reason": "x" * 501}, False),
        ({"decision": "maybe"}, False),
        ({"decision": "approve", "version": 3}, False),  # no extra fields
    ],
)
def test_decision_request_rules(body: dict[str, object], ok: bool) -> None:
    if ok:
        assert DecisionRequest.model_validate(body).decision == body["decision"]
    else:
        with pytest.raises(ValidationError):
            DecisionRequest.model_validate(body)


def _actions(route: APIRoute) -> set[str]:
    found: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if isinstance(dep.call, ActionCheck):
            found.add(dep.call.action)
        stack.extend(dep.dependencies)
    return found


def test_version_routes_are_the_technicians_fn_cfg_03_action() -> None:
    routes = {
        (method, r.path): r
        for r in router.routes
        if isinstance(r, APIRoute)
        for method in r.methods or ()
    }
    for key in (
        ("GET", "/api/v1/config/versions"),
        ("GET", "/api/v1/config/versions/{version}"),
        ("POST", "/api/v1/config/versions/{version}/approve"),
    ):
        assert _actions(routes[key]) == {"FN-CFG-03"}, key
    assert matrix().allowed("technician", "FN-CFG-03")
    assert not matrix().allowed("clinic_admin", "FN-CFG-03")
