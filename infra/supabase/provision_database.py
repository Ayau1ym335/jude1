"""XC-FND-08: create Jude's database login users on a Supabase project (operator tool).

    JUDE_ADMIN_DATABASE_URL=<postgres user's URI> \\
        uv run python infra/supabase/provision_database.py \\
        --confirm-host <pooler host> --password-dir <folder outside the repository>

Run after ``jude-migrate upgrade`` (the migrations create four NOLOGIN group roles and no login
users, no credentials: services/api/SCHEMA.md, "Roles and grants"). This tool creates:

- ``jude_api``    member of ``app_rw`` and ``audit_append`` (the API), ``NOINHERIT``: it has no
  rights of its own and the application switches to ``app_rw`` (and, for the audit append only,
  to ``audit_append``) itself. It also gets SELECT on ``public.alembic_version``, which the
  readiness check reads as the bare login.
- ``jude_worker`` member of ``worker_rw`` (the job worker), which works as its login and so
  inherits that one group,
- ``jude_admin_ro`` member of ``admin_ro`` (read-only inspection), with ``--with-admin-ro``.

Each login gets a generated password, written to ``<password-dir>/<login>.password`` (mode 600,
created here, never overwritten). Without ``--rotate`` an existing login keeps its password and
only has its memberships checked; ``--rotate`` sets a new one (written to a new file).

The admin URI comes from the environment only and is used for these steps only; the application
never holds it. ``--confirm-host`` must repeat the host of that URI. Nothing is printed except
what was done. Through Supabase's pooler a login connects as ``<login>.<project ref>``; the tool
says so. Exit codes: 0 done, 1 refused or failed, 2 usage.
"""

import argparse
import os
from pathlib import Path
import secrets
import sys
import urllib.parse

import psycopg
from psycopg import sql

LOGINS = {
    "jude_api": ("app_rw", "audit_append"),
    "jude_worker": ("worker_rw",),
    "jude_admin_ro": ("admin_ro",),
}
INHERITS = {"jude_api": False, "jude_worker": True, "jude_admin_ro": True}
TABLE_GRANTS = {"jude_api": ("public.alembic_version",)}  # SELECT, for the readiness check
GROUPS = ("app_rw", "worker_rw", "audit_append", "admin_ro")


class RefusedError(Exception):
    pass


def write_password(path: Path, password: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never overwrite
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(password + "\n")


def members(cur: psycopg.Cursor[tuple[object, ...]], login: str) -> set[str]:
    rows = cur.execute(
        """SELECT g.rolname FROM pg_auth_members m
             JOIN pg_roles g ON g.oid = m.roleid JOIN pg_roles u ON u.oid = m.member
            WHERE u.rolname = %s""",
        (login,),
    ).fetchall()
    return {str(r[0]) for r in rows}


def provision(conn: psycopg.Connection[tuple[object, ...]], logins: dict[str, tuple[str, ...]],
              password_dir: Path, rotate: bool) -> list[str]:  # fmt: skip
    done: list[str] = []
    with conn.cursor() as cur:
        missing = [g for g in GROUPS if not cur.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", (g,)).fetchone()]  # fmt: skip
        if missing:
            raise RefusedError(f"group role(s) {missing} missing: run jude-migrate upgrade first")
        for login, groups in logins.items():
            exists = cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone()
            file = password_dir / f"{login}.password"
            if exists is None or rotate:
                if file.exists():
                    raise RefusedError(f"{file.name} exists in the password folder; choose another")
                password = secrets.token_urlsafe(32)
                verb = "ALTER" if exists else "CREATE"
                cur.execute(sql.SQL(f"{verb} ROLE {{}} LOGIN PASSWORD {{}}").format(
                    sql.Identifier(login), sql.Literal(password)))  # fmt: skip
                write_password(file, password)
                done.append(f"{login}: {'password rotated' if exists else 'created'}, "
                            f"password in {file.name}")  # fmt: skip
            else:
                done.append(f"{login}: present, password unchanged")
            inherit = "INHERIT" if INHERITS[login] else "NOINHERIT"
            cur.execute(sql.SQL(f"ALTER ROLE {{}} {inherit}").format(sql.Identifier(login)))
            for table in TABLE_GRANTS.get(login, ()):
                schema, _, name = table.partition(".")
                grant_select = sql.SQL("GRANT SELECT ON {}.{} TO {}")
                cur.execute(grant_select.format(
                    sql.Identifier(schema), sql.Identifier(name), sql.Identifier(login),
                ))  # fmt: skip
            for group in groups:
                if group not in members(cur, login):
                    grant = sql.SQL("GRANT {} TO {}")
                    cur.execute(grant.format(sql.Identifier(group), sql.Identifier(login)))
                    done.append(f"{login}: member of {group}")
            extra = members(cur, login) - set(groups)
            if extra:
                raise RefusedError(f"{login} is also a member of {sorted(extra)}: remove it")
    conn.commit()
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="provision_database", description=__doc__.split("\n")[0])
    parser.add_argument("--confirm-host", required=True, help="repeat the host of the admin URI")
    parser.add_argument("--password-dir", required=True, type=Path)
    parser.add_argument("--rotate", action="store_true", help="set new passwords")
    parser.add_argument("--with-admin-ro", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    url = os.environ.get("JUDE_ADMIN_DATABASE_URL", "")
    if not url:
        sys.stderr.write("refused: set JUDE_ADMIN_DATABASE_URL in the environment\n")
        return 1
    parts = urllib.parse.urlsplit(url)
    if parts.hostname != args.confirm_host:
        sys.stderr.write("refused: --confirm-host does not repeat the host of the admin URI\n")
        return 1
    if not args.password_dir.is_dir():
        sys.stderr.write("refused: --password-dir is not an existing folder\n")
        return 1
    logins = {k: v for k, v in LOGINS.items() if k != "jude_admin_ro" or args.with_admin_ro}
    try:
        with psycopg.connect(url, connect_timeout=30) as conn:
            lines = provision(conn, logins, args.password_dir, args.rotate)
    except (RefusedError, psycopg.Error) as exc:
        sys.stderr.write(f"refused: {type(exc).__name__}: {exc}\n")
        return 1
    ref = (parts.username or "").partition(".")[2]
    if ref and "pooler.supabase.com" in (parts.hostname or ""):
        lines.append(f"through the pooler a login connects as <login>.{ref}")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
