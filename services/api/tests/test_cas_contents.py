"""UT-FN-CAS-02: search pattern, object kinds and route wiring (TSK-CAS-02-B; FR-004).

The queries themselves run on Postgres: tests/integration/test_cas_contents_db.py.
"""

from fastapi.routing import APIRoute
import pytest

from jude_api.domain.cas import contents
from jude_api.domain.cas.routes import router
from jude_api.platform.authz import ActionCheck, matrix


@pytest.mark.parametrize(
    ("q", "pattern"),
    [("J-0A", "J-0A%"), ("50%", "50\\%%"), ("a_b", "a\\_b%"), ("x\\y", "x\\\\y%")],
)
def test_search_text_is_a_literal_prefix(q: str, pattern: str) -> None:
    assert contents._like_prefix(q) == pattern


def test_contents_cover_every_linked_kind() -> None:
    kinds = ("scan", "prescription", "landmark_set", "frame", "measurement_set",
             "design_version", "approval", "export")  # fmt: skip
    assert contents.TYPES == kinds
    assert contents._CONTENTS_SQL.count("SELECT") == len(contents.TYPES)
    assert contents._CONTENTS_SQL.count("%s") == len(contents.TYPES)  # one case_id each


def test_limit_is_bounded() -> None:
    for bad in (0, contents.MAX_LIMIT + 1):
        with pytest.raises(ValueError, match="limit"):
            contents.list_cases(None, q=None, include_archived=False, limit=bad)  # type: ignore[arg-type]


def _actions(route: APIRoute) -> set[str]:
    found: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if isinstance(dep.call, ActionCheck):
            found.add(dep.call.action)
        stack.extend(dep.dependencies)
    return found


def test_reading_routes_are_fn_cas_02_for_both_roles() -> None:
    routes = {(m, r.path): r for r in router.routes if isinstance(r, APIRoute)
              for m in r.methods or ()}  # fmt: skip
    for key in (("GET", "/api/v1/cases"), ("GET", "/api/v1/cases/{case_id}/contents")):
        assert _actions(routes[key]) == {"FN-CAS-02"}, key
    assert matrix().allowed("technician", "FN-CAS-02")
    assert matrix().allowed("clinic_admin", "FN-CAS-02")
