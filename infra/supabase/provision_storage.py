"""XC-FND-08: prepare a Supabase project's Storage for Jude (operator tool, run per project).

    SUPABASE_SECRET_KEY=... uv run python infra/supabase/provision_storage.py \\
        --url https://<ref>.supabase.co --confirm-host <ref>.supabase.co \\
        --account-email jude-storage@<clinic domain> --password-file <path outside the repo>

1. **Buckets:** creates the five DS-19 buckets (scans, artifacts, exports, reports,
   prescriptions) as private buckets, and makes an existing public one private.
2. **Storage account:** creates the application's storage account (confirmed email,
   ``app_metadata.jude_role = blob_writer``), or sets that role on an existing one. A new
   password, generated here, is written only to ``--password-file`` (created with mode 600,
   never overwritten). ``--rotate-password`` replaces the password of an existing account.
3. **Policies:** prints where the SQL is (``storage_policies.sql``). It needs the database, which
   this tool does not touch; run it in the SQL editor.

The secret key comes from the environment only (``SUPABASE_SECRET_KEY``), never an argument, and
is used for these steps only; the application never holds it. ``--confirm-host`` must repeat the
project host, so a wrong URL cannot provision another project. The output names what was done,
without keys or passwords. Exit codes: 0 done, 1 refused or failed, 2 usage.
"""

import argparse
import json
import os
from pathlib import Path
import secrets
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

BUCKETS = ("scans", "artifacts", "exports", "reports", "prescriptions")  # DS-19
ROLE = "blob_writer"
POLICIES = Path(__file__).with_name("storage_policies.sql")


class RefusedError(Exception):
    pass


class Project:
    def __init__(self, url: str, key: str) -> None:
        self.url, self.key = url.rstrip("/"), key

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(  # noqa: S310 - https checked in main()
            f"{self.url}{path}", data=data, method=method,
            headers={"apikey": self.key, "Authorization": f"Bearer {self.key}",
                     "Content-Type": "application/json"},
        )  # fmt: skip
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read()
            try:
                return err.code, json.loads(raw)
            except ValueError:
                return err.code, None


def ensure_buckets(p: Project) -> list[str]:
    status, listing = p.call("GET", "/storage/v1/bucket")
    if status != 200 or not isinstance(listing, list):
        raise RefusedError(f"listing buckets answered {status}")
    existing = {b["id"]: b for b in listing}
    done = []
    for name in BUCKETS:
        if name not in existing:
            status, _ = p.call("POST", "/storage/v1/bucket",
                               {"id": name, "name": name, "public": False})  # fmt: skip
            if status != 200:
                raise RefusedError(f"creating bucket {name} answered {status}")
            done.append(f"bucket {name}: created (private)")
        elif existing[name].get("public"):
            status, _ = p.call("PUT", f"/storage/v1/bucket/{name}", {"public": False})
            if status != 200:
                raise RefusedError(f"making bucket {name} private answered {status}")
            done.append(f"bucket {name}: made private")
        else:
            done.append(f"bucket {name}: present (private)")
    return done


def find_user(p: Project, email: str) -> dict[str, Any] | None:
    page = 1
    while True:
        status, doc = p.call("GET", f"/auth/v1/admin/users?page={page}&per_page=200")
        if status != 200 or not isinstance(doc, dict):
            raise RefusedError(f"listing users answered {status}")
        users = doc.get("users", [])
        for user in users:
            if str(user.get("email", "")).lower() == email.lower():
                return dict(user)
        if len(users) < 200:
            return None
        page += 1


def write_password(path: Path, password: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never overwrite
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(password + "\n")


def ensure_account(p: Project, email: str, password_file: Path | None, rotate: bool) -> str:
    user = find_user(p, email)
    meta = {"jude_role": ROLE}
    if user is None:
        if password_file is None:
            raise RefusedError("a new account needs --password-file")
        password = secrets.token_urlsafe(32)
        status, doc = p.call("POST", "/auth/v1/admin/users", {
            "email": email, "password": password, "email_confirm": True, "app_metadata": meta,
        })  # fmt: skip
        if status != 200:
            raise RefusedError(f"creating the storage account answered {status}")
        write_password(password_file, password)
        return f"storage account: created ({doc.get('id')}), password written to the file"
    change: dict[str, Any] = {"app_metadata": {**user.get("app_metadata", {}), **meta}}
    if rotate:
        if password_file is None:
            raise RefusedError("--rotate-password needs --password-file")
        change["password"] = secrets.token_urlsafe(32)
    status, _ = p.call("PUT", f"/auth/v1/admin/users/{user['id']}", change)
    if status != 200:
        raise RefusedError(f"updating the storage account answered {status}")
    if rotate:
        assert password_file is not None  # noqa: S101 - checked above
        write_password(password_file, change["password"])
        return f"storage account: present ({user['id']}), role set, new password written"
    return f"storage account: present ({user['id']}), role set, password unchanged"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="provision_storage", description=__doc__.split("\n")[0])
    parser.add_argument("--url", required=True, help="https://<ref>.supabase.co")
    parser.add_argument("--confirm-host", required=True, help="repeat the project host")
    parser.add_argument("--account-email", required=True)
    parser.add_argument("--password-file", type=Path, help="new password goes here (mode 600)")
    parser.add_argument("--rotate-password", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    parts = urllib.parse.urlsplit(args.url)
    if parts.scheme != "https" or not parts.hostname:
        sys.stderr.write("refused: --url must be https://<ref>.supabase.co\n")
        return 1
    if parts.hostname != args.confirm_host:
        sys.stderr.write("refused: --confirm-host does not repeat the project host\n")
        return 1
    key = os.environ.get("SUPABASE_SECRET_KEY", "")
    if not key:
        sys.stderr.write("refused: set SUPABASE_SECRET_KEY in the environment\n")
        return 1
    if args.password_file is not None and args.password_file.exists():
        sys.stderr.write("refused: --password-file exists; choose a new path\n")
        return 1
    project = Project(args.url, key)
    try:
        lines = ensure_buckets(project)
        lines.append(ensure_account(project, args.account_email, args.password_file,
                                    args.rotate_password))  # fmt: skip
    except RefusedError as exc:
        sys.stderr.write(f"refused: {exc}\n")
        return 1
    lines.append("policies: run infra/supabase/storage_policies.sql in the project's SQL editor")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
