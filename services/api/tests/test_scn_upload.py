"""UT-FN-SCN-01: upload cap and the upload's idempotency hash (TSK-SCN-01-B; NFR-03, FN-API-01).

The upload itself runs on Postgres: tests/integration/test_scn_upload_db.py.
"""

import uuid

import pytest

from jude_api.domain.scn.upload import CAP_ENV, PARSE, upload_cap
from jude_api.platform import deps
from jude_api.platform.authz import matrix
from jude_api.platform.errors import ApiError
from jude_api.platform.idempotency import UploadKey, request_sha

WHO = deps.Requester(user_id=uuid.UUID(int=9), role="technician", session_id="0" * 64,
                     ui_session_id=None)  # fmt: skip


def test_the_cap_is_the_deployments_and_has_no_default() -> None:
    assert upload_cap({CAP_ENV: "52428800"}) == 52_428_800
    for raw in ({}, {CAP_ENV: ""}, {CAP_ENV: "0"}, {CAP_ENV: "-5"}, {CAP_ENV: "50MB"},
                {CAP_ENV: "1e6"}):  # fmt: skip
        with pytest.raises(ApiError) as err:
            upload_cap(raw)
        assert err.value.code == "CONFIG_NOT_SET"


def test_upload_requests_hash_the_body_digest() -> None:
    key = UploadKey(WHO, str(uuid.uuid4()), "POST", "/api/v1/cases/J-0000005C/scans?file_name=a")
    a, b = key.bind("ab" * 32), key.bind("cd" * 32)
    assert a.request_sha == request_sha(key.method, key.path, ("sha256:" + "ab" * 32).encode())
    assert a.request_sha != b.request_sha  # another file with the same key is not a replay
    assert (a.who, a.key) == (WHO, key.key)


def test_parse_job_and_permissions() -> None:
    assert (PARSE.name, PARSE.idempotent) == ("scan.parse.v1", True)
    assert matrix().allowed("technician", "FN-SCN-01")
    assert not matrix().allowed("clinic_admin", "FN-SCN-01")
