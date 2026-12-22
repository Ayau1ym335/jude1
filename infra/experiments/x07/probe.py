"""XC-EXP-07 (X-07) probe: can the app's Storage credential overwrite, move or delete a stored
object? (TD-13, TQ-03, MA-05; SEC-08, FR-011.) Run only against a SCRATCH Supabase project.

    uv run python infra/experiments/x07/probe.py immutability OUT_DIR
    uv run python infra/experiments/x07/probe.py export OUT_DIR   (for backup_drill.sh)
    uv run python infra/experiments/x07/probe.py summarise OUT_DIR   (recompute summary.json)

Environment (no defaults; the probe refuses to start without every one):

    X07_URL             https://<scratch-ref>.supabase.co
    X07_APP_KEY         the credential the API would use for Storage (IF-04)
    X07_ADMIN_KEY       an administrative key of the scratch project (bucket setup only)
    X07_BUCKET          a bucket created for this experiment
    X07_RUNS            number of runs (the protocol uses 20)
    X07_CONFIRM         must be exactly "scratch project, synthetic data only"

Optional:

    X07_APP_APIKEY      the project API key sent as ``apikey`` with X07_APP_KEY, when
                        X07_APP_KEY is a user's access token (a JWT is not an API key)
    X07_LABEL           a label mixed into the synthetic bytes, so that each series
                        (run1, run2, ...) stores fresh objects

Safety: the probe refuses to run if X07_URL equals SUPABASE_URL (the configured project) and
uploads synthetic bytes only. Every attempt is recorded, whether it was refused or allowed,
together with whether the original object was still intact afterwards (by SHA-256).

Attempts per run, each against an object stored under its content address <sha[:2]>/<sha>:
    upsert_false   POST without x-upsert, different bytes to the same key
    upsert_true    POST with x-upsert: true
    update_put     PUT to the same key
    move           POST /object/move to another key
    copy_over      POST /object/copy of another object onto the key
    delete_one     DELETE /object/<bucket>/<key>
    delete_batch   DELETE /object/<bucket> {"prefixes": [key]}
"""

import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import time
from typing import Any
import urllib.error
import urllib.request

CONFIRM = "scratch project, synthetic data only"
REQUIRED = ("X07_URL", "X07_APP_KEY", "X07_ADMIN_KEY", "X07_BUCKET", "X07_RUNS", "X07_CONFIRM")
ATTEMPTS = ("upsert_false", "upsert_true", "update_put", "move", "copy_over", "delete_one",
            "delete_batch")  # fmt: skip


def settings() -> dict[str, str]:
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        sys.exit(f"x07: set {', '.join(missing)} (no defaults)")
    env = {k: os.environ[k] for k in REQUIRED}
    if env["X07_CONFIRM"] != CONFIRM:
        sys.exit(f'x07: X07_CONFIRM must be exactly "{CONFIRM}"')
    if not env["X07_URL"].startswith("https://"):
        sys.exit("x07: X07_URL must be https")
    if os.environ.get("SUPABASE_URL", "").rstrip("/") == env["X07_URL"].rstrip("/"):
        sys.exit("x07: X07_URL is the configured project (SUPABASE_URL): refusing")
    return env


def call(env: dict[str, str], key: str, method: str, path: str, *, body: bytes | None = None,
         headers: dict[str, str] | None = None) -> tuple[int, bytes, float]:  # fmt: skip
    """One Storage REST call; (status, body, seconds). Errors are answers, not exceptions."""
    req = urllib.request.Request(  # noqa: S310 - https only, checked in settings()
        f"{env['X07_URL'].rstrip('/')}/storage/v1{path}", data=body, method=method,
        headers={"Authorization": f"Bearer {key}", "apikey": apikey(env, key),
                 **(headers or {})},
    )  # fmt: skip
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - https only
            return resp.status, resp.read(), time.perf_counter() - start
    except urllib.error.HTTPError as err:
        return err.code, err.read(), time.perf_counter() - start
    except (urllib.error.URLError, OSError):  # connection reset or timeout: no answer
        return 0, b"", time.perf_counter() - start


def apikey(env: dict[str, str], key: str) -> str:
    app_apikey = os.environ.get("X07_APP_APIKEY")
    return app_apikey if app_apikey and key == env["X07_APP_KEY"] else key


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key_of(data: bytes) -> str:
    sha = sha256(data)
    return f"{sha[:2]}/{sha}"


def payload(run: int, part: str) -> bytes:
    """Synthetic, deterministic bytes (no patient data, no randomness)."""
    label = os.environ.get("X07_LABEL", "")
    text = f"X-07 synthetic object {label} run={run} part={part} "
    return (text.encode() * 4096)[: 64 * 1024]


def put(env: dict[str, str], key: str, data: bytes, *, upsert: bool | None = None,
        method: str = "POST") -> tuple[int, float]:  # fmt: skip
    headers = {"Content-Type": "application/octet-stream"}
    if upsert is not None:
        headers["x-upsert"] = "true" if upsert else "false"
    path = f"/object/{env['X07_BUCKET']}/{key}"
    status, _, secs = call(env, env["X07_APP_KEY"], method, path, body=data, headers=headers)
    return status, secs


def intact(env: dict[str, str], key: str, sha: str) -> bool:
    # read with the admin key: a restricted credential's SELECT policy must not hide a change
    status, body, _ = call(env, env["X07_ADMIN_KEY"], "GET",
                           f"/object/authenticated/{env['X07_BUCKET']}/{key}")  # fmt: skip
    return status == 200 and sha256(body) == sha


def attempt(env: dict[str, str], name: str, run: int, key: str) -> tuple[int, float]:
    other = payload(run, f"other-{name}")
    bucket = env["X07_BUCKET"]
    json_headers = {"Content-Type": "application/json"}
    if name == "upsert_false":
        return put(env, key, other, upsert=False)
    if name == "upsert_true":
        return put(env, key, other, upsert=True)
    if name == "update_put":
        return put(env, key, other, method="PUT")
    if name == "move":
        body = json.dumps({"bucketId": bucket, "sourceKey": key,
                           "destinationKey": f"moved/{run}/{key}"}).encode()  # fmt: skip
        status, _, secs = call(env, env["X07_APP_KEY"], "POST", "/object/move", body=body,
                               headers=json_headers)  # fmt: skip
        return status, secs
    if name == "copy_over":
        src = key_of(other)
        put(env, src, other, upsert=False)
        body = json.dumps({"bucketId": bucket, "sourceKey": src, "destinationKey": key}).encode()
        status, _, secs = call(env, env["X07_APP_KEY"], "POST", "/object/copy", body=body,
                               headers=json_headers)  # fmt: skip
        return status, secs
    if name == "delete_one":
        status, _, secs = call(env, env["X07_APP_KEY"], "DELETE", f"/object/{bucket}/{key}")
        return status, secs
    body = json.dumps({"prefixes": [key]}).encode()
    status, _, secs = call(env, env["X07_APP_KEY"], "DELETE", f"/object/{bucket}", body=body,
                           headers=json_headers)  # fmt: skip
    return status, secs


def immutability(out: Path) -> None:
    env = settings()
    runs = int(env["X07_RUNS"])
    out.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for run in range(1, runs + 1):
        for name in ATTEMPTS:
            original = payload(run, name)
            key, sha = key_of(original), sha256(original)
            stored, put_secs = put(env, key, original, upsert=False)
            status, secs = attempt(env, name, run, key)
            rows.append({"run": run, "attempt": name, "stored_status": stored,
                         "status": status, "allowed": 200 <= status < 300,
                         "intact_after": intact(env, key, sha), "seconds": round(secs, 6),
                         "put_seconds": round(put_secs, 6)})  # fmt: skip
    with (out / "results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    status, version, _ = call(env, env["X07_APP_KEY"], "GET", "/version")
    (out / "env.json").write_text(json.dumps({
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "project_host": env["X07_URL"].split("//", 1)[1], "bucket": env["X07_BUCKET"],
        "storage_version": version.decode(errors="replace") if status == 200 else None,
        "client": {"python": platform.python_version(), "os": platform.platform()},
        "runs": runs,
    }, indent=2) + "\n", encoding="utf-8")  # fmt: skip
    summarise(out)


def p95(values: list[float]) -> float:
    s = sorted(values)
    return s[max(0, min(len(s) - 1, -(-95 * len(s) // 100) - 1))]  # nearest rank


def summarise(out: Path) -> None:
    rows = list(csv.DictReader((out / "results.csv").open(encoding="utf-8")))
    summary = {}
    for name in ATTEMPTS:
        mine = [r for r in rows if r["attempt"] == name]
        secs = [float(r["seconds"]) for r in mine]
        summary[name] = {
            "runs": len(mine),
            "allowed": sum(r["allowed"] == "True" for r in mine),
            "original_intact_after": sum(r["intact_after"] == "True" for r in mine),
            "median_s": round(statistics.median(secs), 6) if secs else None,
            "p95_s": round(p95(secs), 6) if secs else None,
        }
    # The stored bytes decide, not the status: a batch delete that row-level security filters
    # answers 200 with an empty list and deletes nothing. ``allowed`` (2xx) stays reported.
    verdict = all(v["runs"] > 0 and v["original_intact_after"] == v["runs"]
                  for v in summary.values())  # fmt: skip
    (out / "summary.json").write_text(json.dumps(
        {"attempts": summary, "app_credential_cannot_change_objects": verdict}, indent=2) + "\n",
        encoding="utf-8")  # fmt: skip


def read(env: dict[str, str], method: str, path: str, **kw: Any) -> tuple[int, bytes]:
    """An admin read for the export, tried up to three times while there is no answer."""
    for attempt_no in range(3):
        status, body, _ = call(env, env["X07_ADMIN_KEY"], method, path, **kw)
        if status != 0:
            break
        time.sleep(2 * (attempt_no + 1))
    return status, body


def export(out: Path) -> None:
    """Download every object of the bucket to OUT_DIR/<key> (input of the backup drill)."""
    env = settings()
    out.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"prefix": "", "limit": 10000}).encode()
    status, listing = read(env, "POST", f"/object/list/{env['X07_BUCKET']}", body=body,
                           headers={"Content-Type": "application/json"})  # fmt: skip
    if status != 200:
        sys.exit(f"x07: listing the bucket answered {status}")
    for folder in json.loads(listing):
        prefix = folder["name"]
        status, inner = read(env, "POST", f"/object/list/{env['X07_BUCKET']}",
                             body=json.dumps({"prefix": prefix, "limit": 10000}).encode(),
                             headers={"Content-Type": "application/json"})  # fmt: skip
        for obj in json.loads(inner) if status == 200 else []:
            if obj.get("id") is None:  # a deeper folder (e.g. moved/<run>/): not content-addressed
                continue
            key = f"{prefix}/{obj['name']}"
            status, data = read(env, "GET",
                                f"/object/authenticated/{env['X07_BUCKET']}/{key}")  # fmt: skip
            if status != 200:
                sys.exit(f"x07: reading {key} answered {status}: the export is incomplete")
            (out / prefix).mkdir(parents=True, exist_ok=True)
            (out / key).write_bytes(data)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("immutability", "export", "summarise"):
        sys.exit(__doc__)
    {"immutability": immutability, "export": export,
     "summarise": summarise}[sys.argv[1]](Path(sys.argv[2]))  # fmt: skip
