"""Walking-skeleton demo (XC-WSK-01): a synthetic phantom through the running dev stack.

    just up                                    # JUDE_ENVIRONMENT=test in compose.yaml
    JUDE_LOGIN=<technician> uv run python tools/wsk/demo.py [phantom.stl] [--out DIR]

The password is read from JUDE_PASSWORD, or prompted without echo. The account must be a
technician (create one as clinic admin: POST /api/v1/users). Only synthetic fixtures may be
used (SEC-17): the default phantom is T2/cap_planar_z-20.

Steps, each through the product API (the dev routes exist only in a test environment):
upload -> prepare job (import, mm, test-only frame, closure, validity, display LOD) ->
approve (minimal, test_only) -> export job (STL + re-import + manifest) -> download STL and
manifest. It prints the hashes, the re-import deviation and where the files were saved, and
the viewer URL of the positive.
"""

import argparse
import getpass
import http.cookiejar
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PHANTOM = ROOT / "tests" / "fixtures" / "T2" / "cap_planar_z-20" / "mesh.stl"
DEV = "/api/v1/dev/wsk"
POLL_S = 0.5
WAIT_S = 300


class Api:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self.csrf: str | None = None

    def call(self, method: str, path: str, body: bytes | None = None,
             content_type: str = "application/json", mutate: bool = False) -> Any:  # fmt: skip
        headers = {"Content-Type": content_type} if body is not None else {}
        if mutate:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)  # noqa: S310 - the operator's own stack URL
        with self.opener.open(req) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
        return json.loads(data) if ctype.startswith("application/json") else data

    def login(self, login: str, password: str) -> None:
        body = json.dumps({"login": login, "password": password}).encode()
        self.csrf = self.call("POST", "/api/v1/auth/login", body)["csrf_token"]

    def wait_job(self, job_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            job: dict[str, Any] = self.call("GET", f"/api/v1/jobs/{job_id}")
            if job["status"] in ("succeeded", "failed"):
                time.sleep(2 * POLL_S)  # the completion handler applies the result next
                return job
            time.sleep(POLL_S)
        raise SystemExit(f"job {job_id} did not finish in {WAIT_S} s")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("phantom", nargs="?", type=Path, default=DEFAULT_PHANTOM)
    parser.add_argument("--url", default=os.environ.get("JUDE_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--out", type=Path, default=Path("wsk-out"))
    args = parser.parse_args(argv)
    login = os.environ.get("JUDE_LOGIN") or input("technician login: ")
    password = os.environ.get("JUDE_PASSWORD") or getpass.getpass("password: ")

    api = Api(args.url)
    api.login(login, password)
    started = api.call("POST", f"{DEV}/runs", args.phantom.read_bytes(),
                       "application/octet-stream", mutate=True)  # fmt: skip
    case_id = started["case_id"]
    print(f"case {case_id}: prepare job {started['job_id']}")
    job = api.wait_job(started["job_id"])
    if job["status"] != "succeeded":
        print(f"prepare failed: {job['error_code']} {job.get('message_ru') or ''}")
        return 1
    run = api.call("GET", f"{DEV}/runs/{case_id}")
    version = run["version"]
    print(f"design version {version['number']} {version['status']}, "
          f"geometry_sha {version['geometry_sha']}")  # fmt: skip
    print(f"viewer: {args.url}/cases/{case_id}/view/{run['artifacts']['positive']}")
    approval = api.call("POST", f"{DEV}/versions/{version['id']}/approve", b"", mutate=True)
    print(f"approved (test_only): {approval['approval_id']}")
    queued = api.call("POST", f"{DEV}/approvals/{approval['approval_id']}/export", b"",
                      mutate=True)  # fmt: skip
    job = api.wait_job(queued["job_id"])
    if job["status"] != "succeeded":
        print(f"export failed: {job['error_code']} {job.get('message_ru') or ''}")
        return 1
    exp = api.call("GET", f"{DEV}/runs/{case_id}")["export"]
    args.out.mkdir(parents=True, exist_ok=True)
    stl = args.out / f"{case_id}_v{version['number']}.stl"
    stl.write_bytes(api.call("GET", f"/api/v1/blobs/{exp['stl_sha']}"))
    manifest = args.out / f"{case_id}_v{version['number']}.manifest.json"
    manifest.write_bytes(api.call("GET", f"/api/v1/blobs/{exp['manifest_sha']}"))
    print(f"re-import passed={exp['reimport_passed']} max deviation "
          f"{exp['reimport_max_dev_mm']} mm (tolerance {exp['reimport_tolerance_mm']} mm), "
          f"released={exp['released']} (test_only work is never released)")  # fmt: skip
    print(f"saved {stl} (sha256 {exp['stl_sha']}) and {manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
