# Runbook: Supabase project wiring for Jude (XC-FND-08)

This runbook wires a Supabase project to Jude: Storage as the blob store (IF-04), as decided after X-07 (IDR-07, [XC-EXP-07](../experiments/XC-EXP-07.md) §6), and Postgres with its least-privilege login users. Do it once for each project: scratch, staging and pilot.

## What it sets up

| Item            | Value                                                                                                                                                                                                   |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Buckets         | `scans`, `artifacts`, `exports`, `reports`, `prescriptions` (DS-19). All private.                                                                                                                       |
| Storage account | One Supabase Auth account per project, with `app_metadata.jude_role = blob_writer`. Only the project's secret key can set `app_metadata`, so an account someone signs up for themselves gets no access. |
| Policies        | `infra/supabase/storage_policies.sql`: the account may **insert and read** in the five buckets. There is no update and no delete policy.                                                                |
| Application     | `SupabaseBlobStore` signs in as the storage account and renews its session itself. It never holds the secret key.                                                                                       |

Even the application's own code cannot replace or delete a stored object: X-07 run 2 left 140 of 140 originals intact. Erasure is the FN-BLB-04 purge procedure, which uses the secret key.

## Steps

Part A sets up Storage (steps 1–7). Part B sets up the database (steps 8–11).

### Part A: Storage

1. **Use the right project.** Never use a project that holds real data for tests. The live contract test writes synthetic objects, which only the purge procedure can remove.
2. **Provision buckets and the storage account.** The secret key comes from the environment only:
   ```sh
   SUPABASE_SECRET_KEY=<project secret key> uv run python infra/supabase/provision_storage.py \
     --url https://<ref>.supabase.co --confirm-host <ref>.supabase.co \
     --account-email jude-storage@<clinic domain> --password-file <path outside the repository>
   ```
   - The tool prints what it did, without keys or passwords.
   - The account's password is written only to `--password-file`. The tool creates that file and never overwrites it.
   - Re-running is safe: existing buckets stay, a public bucket is made private, and the account keeps its password. `--rotate-password` sets a new password, written to a new file.
3. **Apply the policies.** Run `infra/supabase/storage_policies.sql` in the project's SQL editor. The final query lists the policies on `storage.objects`. No other policy may give `authenticated` update or delete on the Jude buckets.
4. **Recommended:** under Authentication settings, turn off public sign-ups. Accounts are created by the clinic admin (FN-IAM-05) in Jude's own database, not in Supabase Auth.
5. **Configure the deployment.** These are secrets in the deployment's secret store, not in the repository:
   ```sh
   JUDE_BLOB_STORE=supabase
   JUDE_SUPABASE_URL=https://<ref>.supabase.co
   JUDE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
   JUDE_STORAGE_ACCOUNT_EMAIL=jude-storage@<clinic domain>
   JUDE_STORAGE_ACCOUNT_PASSWORD=<from the password file>
   ```
   Both the API and the worker need them. `/readyz` reports `storage: ok` once the account can sign in and Storage answers.
6. **Run the live contract test:**
   ```sh
   JUDE_TEST_SUPABASE_LIVE=1 uv run pytest services/api/tests/test_blb_supabase_live.py
   ```
   It checks that put twice gives the same SHA and one object, that every bucket accepts objects, and that an unknown key is reported as not found. It also checks that upsert, update, move, delete and batch delete with the storage account fail and leave the original intact.
7. **Record the setup in the deployment record** (XC-FND-07):
   - project ref and region (the host that runs the services must be in the same region, IDR-07);
   - adapter `supabase-storage/1`;
   - the date the policies were applied;
   - the date of the live test run.

### Part B: Postgres

8. **Get the admin connection string.** In the dashboard, open Connect and copy the **Session pooler** URI (user `postgres.<ref>`). If you don't know the password, reset it under Project Settings → Database. Keep the URI in a git-ignored env file or the operator's secret store, never in the repository or in chat.
9. **Apply the migrations:**
   ```sh
   JUDE_DATABASE_URL=<admin URI> uv run jude-migrate upgrade
   ```
   They create the schemas, tables and four `NOLOGIN` group roles (`app_rw`, `worker_rw`, `audit_append`, `admin_ro`), and no login users or credentials.
10. **Create the login users:**
    ```sh
    JUDE_ADMIN_DATABASE_URL=<admin URI> uv run python infra/supabase/provision_database.py       --confirm-host <pooler host> --password-dir <folder outside the repository> [--with-admin-ro]
    ```
    - `jude_api` is a member of `app_rw` and `audit_append`. It is `NOINHERIT`: it has no rights of its own, and the application switches to `app_rw` (and for the audit append only, `audit_append`). It also gets SELECT on `public.alembic_version` for the readiness check.
    - `jude_worker` is a member of `worker_rw`; `jude_admin_ro` (optional) is a member of `admin_ro`.
    - Each password is generated, written to `<password-dir>/<login>.password` (mode 600, never overwritten) and not printed. Re-running keeps existing passwords and repairs memberships; `--rotate` sets new ones.
11. **Point the services at the project.** Through the pooler a login connects as `<login>.<project ref>`:
    ```sh
    JUDE_DATABASE_URL=postgresql://jude_api.<ref>:<password>@<pooler host>:5432/postgres     # API
    JUDE_DATABASE_URL=postgresql://jude_worker.<ref>:<password>@<pooler host>:5432/postgres  # worker
    JUDE_ENVIRONMENT=test | production    # no default; the database records it on first start
    ```
    Use the Session pooler (or a direct connection), not the Transaction pooler: the services use `SET ROLE` and session settings.
    - **Connection timeout:** the services give up opening a connection after 2 seconds (`JUDE_DB_CONNECT_TIMEOUT_S`, whole seconds 1–60). That suits a host in the project's region, as IDR-07 requires. From a distant computer a pooler connection takes about 3 seconds, so set it to 10 there (development and checks only).

After step 11, `/readyz` should report `database`, `migrations` and `storage` as ok. The three login users were verified on the scratch project: the API cannot delete or update `data.artifact` rows or read the audit log, the worker sees only `ops.job` (and the deployment record and configuration it needs), and the read-only login cannot write.

## Notes

- **Upload size:** Supabase caps the size of a single standard upload (50 MB on the free plan, configurable on paid plans). Set each bucket's limit at or above the scan size cap that the clinic configures. An upload over the limit fails with `STORAGE_UNAVAILABLE`.
- **Reads:** reads go by SHA-256 alone. The adapter looks in `artifacts`, `scans`, `exports`, `reports`, then `prescriptions`, and remembers where it found each SHA.
- **Errors:** Storage reports errors as HTTP 400 with a `code` in the response body. `KeyAlreadyExists` means the identical bytes are already stored, so the put succeeds without rewriting. `NoSuchKey` means not found. Anything else is `STORAGE_UNAVAILABLE`.
- **Backups:** a separate daily encrypted restic backup to another provider (IDR-07; tested in the X-07 drill) is FN-OPS-05.
