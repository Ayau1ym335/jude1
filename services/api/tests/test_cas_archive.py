"""UT-FN-CAS-03: archive route wiring (TSK-CAS-03-B; FR-003).

The archive itself runs on Postgres: tests/integration/test_cas_archive_db.py.
"""

from fastapi.routing import APIRoute

from jude_api.domain.cas.routes import router
from jude_api.platform.authz import ActionCheck, matrix


def test_only_the_clinic_admin_archives_and_nothing_deletes() -> None:
    routes = {(m, r.path): r for r in router.routes if isinstance(r, APIRoute)
              for m in r.methods or ()}  # fmt: skip
    archive = routes[("POST", "/api/v1/cases/{case_id}/archive")]
    actions = {d.call.action for d in archive.dependant.dependencies
               if isinstance(d.call, ActionCheck)}  # fmt: skip
    assert actions == {"FN-CAS-03"}
    assert matrix().allowed("clinic_admin", "FN-CAS-03")
    assert not matrix().allowed("technician", "FN-CAS-03")
    assert not [k for k in routes if k[0] == "DELETE"]
