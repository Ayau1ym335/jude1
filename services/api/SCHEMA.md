# Database schema baseline (XC-FND-05)

This document describes the schema created by migration `0001_baseline` ([0001_baseline.py](src/jude_api/migrations/versions/0001_baseline.py)). Read it before you add a migration in a later task.

- **Sources:** DATA_STRUCTURES_AND_INTERFACES_v1.0 §1 (DS-04…DS-25) and §3.1 (zones); FN-AUD-06, FN-CAS-01, FN-JOB-01; IDR-02, IDR-03, IDR-06, IDR-07.
- **Engineering-lead decisions of 2026-11-18:**
  - `artifact` lives in its own schema, `data`, as DS-19 and TECHNICAL_DESIGN specify. There are therefore six schemas, not the five the WBS mentions.
  - Every table whose columns are specified in the DS set is created here.

## Running migrations

| Command | What it does |
|---|---|
| `jude-migrate upgrade` | Applies migrations up to head. Reads `JUDE_DATABASE_URL`. The `migrate` compose service runs it before api and worker start. |
| `jude-migrate sql` / `just migrate-sql` | Prints the SQL without running it, for review before applying to Supabase. |
| `just test-int` | Starts a throwaway Postgres, migrates fresh empty databases and runs the integration tests (`pytest -m integration`). CI runs the same tests in `.github/workflows/db.yml`. |

Migrations are **forward-only**: `downgrade()` raises, and a fix is a new migration. Migrations are hand-written SQL, with no ORM autogenerate. They ship inside the `jude_api` package (`src/jude_api/migrations/`) so the API image can apply them.

## Schemas and tables

| Schema | Zone | Tables |
|---|---|---|
| `clinical` | Z-CLIN | `"case"` (quoted: `case` is a keyword), `consent_ref`, `prescription`, `scan_metadata`, `scan_metadata_correction`, `scan_secondary_use` |
| `geometry` | Z-GEO | `scan`, `landmark_set`, `landmark`, `landmark_history`, `frame`, `measurement_set`, `measurement_value`, `design`, `design_version`, `operation`, `validity_report` |
| `governance` | Z-GOV | `config_version`, `measurement_definition`, `approval`, `export` |
| `data` | Z-GEO (blob refs) | `artifact` |
| `audit` | Z-AUD | `audit_event` (hashed core), `audit_summary` (erasable), `chain_head` |
| `ops` | Z-OPS | `job`, `idempotency_key` |

### Tables left to the tasks that own them

These tables have no column specification yet, so the owning task's migration creates them:

- `governance`: `role_grant` (IAM), `rejection`, `report`, `template*`, `frame_definition`. (`user`, `login_failure` and `session` came with `0003_iam_accounts`.)
- `clinical.cohort` (conditional)
- `ops.backup_record`, `ops.blob_verification`

### Supersession (`0022_supersession`, TSK-ANA-05-J)

An upstream change supersedes everything built on it, in the same transaction (FN-ANA-05, SAF-08). The upstream change is a cleanup change that regenerates scan_prepared, a landmark change, or a frame recomputation.
- **Columns** on `geometry.landmark_set`, `geometry.frame` and `geometry.measurement_set`:
  - `superseded_at`: when;
  - `superseded_by` (jsonb): the upstream change, `{type, id}`;
  - `superseded_reason`: `cleanup_changed`, `landmark_changed` or `frame_recomputed`.
- **Rules:** the three are set together (CHECK). Once set they are final: a trigger refuses any later change with `ILLEGAL_STATE`.
- **Design versions** use their status `superseded` (0007). Approvals keep their record; their versions are no longer exportable.

### Scan cleanup ops (`0026_cleanup_ops`, TSK-SCN-11-B)

FN-SCN-11 records the technician's cleanup of a scan as ops replayed from scan_mm into scan_prepared (nothing is repaired silently):
- **`geometry.cleanup_op`**: one row per op, keyed `(scan_id, seq)`: `type` (`cleanup.remove_faces`, `cleanup.fill_holes`, `cleanup.decimate`), `op_version`, `params` (a remove_faces op keeps the removed face ids, DATA-16), `enabled`, an undo mark (`undone_by`, `undone_at`: the op stays recorded, out of the chain) and the status of its last replay (`pending`, `ok`, `skipped`, `rejected`, `failed`, `not_run`) with `reason_code` and `report`. app_rw has SELECT, INSERT and UPDATE of the flag, undo and status columns only; rows are never deleted.
- **`geometry.scan`**: `cleanup_job_id` (the current replay; an older result is discarded), `prepared_sha` (the scan_prepared artifact, or scan_mm itself while no op is enabled) and `cleanup_reason` (the code that stopped the last replay; the previous scan_prepared is kept).
- A change supersedes what was built on the scan (FN-ANA-05, `cleanup_changed`) in the same transaction and is audited as `cleanup.op_changed`; so is each replay's outcome.

### Scan outcome: rescanned (`0025_scan_outcome_rescanned`, TSK-SCN-10-B)

FN-SCN-10 tags a scan's outcome after the gate (`PUT /api/v1/scans/{id}/outcome`); `rescanned` carries its details on `geometry.scan`:
- **`outcome_category`** and **`outcome_config_version`**: the reason category from the clinic's `reason_categories` and that configuration's version.
- **`outcome_superseding_scan_id`**: the scan that replaces this one (FK; never itself, CHECK). The API checks that it belongs to the same case.
- **CHECK:** the three are set exactly when the tag is `rescanned`. Every tag change is audited as `scan.outcome_tagged` (before and after).

### Gate override and scan outcome tag (`0024_gate_override`, TSK-SCN-07-B)

A technician may continue past a quality-gate **warning** with a recorded reason (FN-SCN-07); a block cannot be overridden:
- **`geometry.gate_override`**: one row per overridden gate evaluation (`UNIQUE (gate_job_id)`): the metrics that warned, the reason (10–500 characters once trimmed, CHECK), its category from the clinic's `reason_categories` and that configuration's version, who and when. app_rw has SELECT and INSERT only, so an override is never changed or removed. A newer evaluation of the gate is not covered by an older override.
- **`geometry.scan.outcome_tag`** (DATA-17): `accepted`, `accepted_with_override` or `rescanned`, with `outcome_tagged_by` and `outcome_tagged_at` (set together, CHECK). An override sets `accepted_with_override`; FN-SCN-10 sets the others.
- The audit event `scan.gate_override` carries the category and the metrics; the reason text stays in the row.

### Scan quality gate (`0023_scan_quality_gate`, TSK-SCN-06-J)

When the integrity report is stored, its completion queues `scan.gate.v1` (FN-SCN-06) with the report's metrics and the active `quality_gate`. The result lands on `geometry.scan`:
- **`gate_job_id`**: the job of the current evaluation. A result from an older job is discarded.
- **`gate_result`** (jsonb): `overall` (`pass`, `warn` or `block`), `per_metric` (metric, value, threshold, action, result) and the configuration version. A failed job stores `outcome: failed` and its code; while the gate is not configured that code is `CONFIG_NOT_SET`, never a pass.
- **CHECK:** a result needs the job.

### Scan size check (`0021_scan_size_check`, TSK-SCN-08-J)

When the scan exists in mm, its completion also queues `scan.size_check.v1` (FN-SCN-08), a second barrier against unit errors. The outcome lands on `geometry.scan`:
- **`size_check_job_id`**: the job of the current check. A result from an older job is discarded.
- **`size_check`** (jsonb): `outcome` (`within`, `outside` or `not_configured`), the extents sorted largest first, the configured range sorted the same way, and the configuration version. It is a warning or a notice, never a block. A failed job stores `failed` and its code.

### Scan integrity report (`0020_scan_integrity`, TSK-SCN-05-J)

When the scan exists in mm, its completion queues `scan.integrity.v1` (FN-SCN-05). The outcome lands on `geometry.scan`:
- **`integrity_job_id`**: the job of the current report. A result from an older job is discarded.
- **`integrity_report`** (jsonb): the FN-KVL-01..06 metrics and the kernel version, when the job succeeded.
- **`integrity_reason`**: the catalogued code when it failed (`SELF_INTERSECTION_TIMEOUT`, `PARAM_NOT_SET` …). A refused report is never stored as zeros.
- **CHECK:** a report and a reason never coexist, and both need the job.

### Deployment environment (`0019_deployment_environment`, TSK-CFG-07-J)

The database records which environment it serves, so production refuses test fixture values (FN-CFG-07):
- **`governance.deployment`** has one row (`singleton = true`): `environment` (`production` or `test`) and `recorded_at`. The API records it on its first start, from `JUDE_ENVIRONMENT`; there is no default. app_rw has SELECT and INSERT only, so the row is never changed.
- **A mismatch refuses start:** an API started with the other environment logs `CONFIG_TEST_VALUE_IN_PROD` and exits.
- **Triggers:** once the deployment is production, any `governance.config_version` row with `test_only` is refused. Recording production is also refused while a test_only version exists. Both raise SQLSTATE `P0001` with the prefix `CONFIG_TEST_VALUE_IN_PROD`.
- **worker_rw** gets USAGE on `governance` and SELECT on `config_version` and `deployment`, for its start-up check and `jude-config-check`.

### Scan metadata record (`0018_scan_metadata_record`, TSK-SCN-09-B)

`clinical.scan_metadata` (baseline) is the acquisition record of a scan (FN-SCN-09, DATA-01):
- **Explicit 'unknown':** `unknown_fields` lists the fields stated unknown. A CHECK per field keeps the column NULL exactly when it is listed, so NULL never means "not answered". `acquisition_date_unknown` is held equal to listing `acquisition_date`. `updated_by` gains a foreign key to the user.
- **Lock (FR-181):** once the scan has a measurement set (`geometry.measurement_set` via `geometry.frame.scan_id`), the API refuses changes with `METADATA_LOCKED`.
- **Corrections** after the lock go to `clinical.scan_metadata_correction`: one row per corrected field, linked to the original record (`scan_id`), with `value_before` / `value_after` (jsonb: the value or `"unknown"`), a non-blank `reason`, who and when. The original row is kept. app_rw has SELECT and INSERT only.

### Scan secondary use (`0017_scan_secondary_use`, TSK-CAS-05-B)

`clinical.scan_secondary_use` is the history of each scan's permitted secondary use (FN-CAS-05, DATA-14):
- **One row per change**, `seq` 1, 2, … per scan; the highest `seq` is current. A scan with no row is `not_permitted`, the FS default.
- **`level`**: `not_permitted` < `internal_qa` < `model_development` < `external_sharing` (CHECK).
- **`consent_version`**: the case's consent reference the level relies on. It is required above `not_permitted` (CHECK) and is a composite foreign key `(case_id, consent_version)` to `clinical.consent_ref`.
- **Append-only for the application:** app_rw has SELECT and INSERT only.

### Scan unit (`0016_scan_unit`, TSK-SCN-04-B)

`geometry.scan` records the technician's statement of the file's unit and the resulting mm scan (FN-SCN-04, FR-012):
- **`unit`** (`mm`, `cm`, `m`, `inch`), **`unit_confirmed_by`**, **`unit_confirmed_at`** and **`unit_job_id`** (the `scan.to_mm.v1` job): set together or not at all (CHECK). There is no default unit.
- **`mm_sha`**: the `scan_mm` artifact, set by the job's completion. It needs a unit (CHECK).
- **Status `unit_confirmed`** requires `mm_sha` and `import_sha` (CHECK).

### Scan case confirmation (`0015_scan_case_confirmation`, TSK-SCN-03-B)

- **`geometry.scan.case_confirmed_by`** (FK to the user) and **`case_confirmed_at`**: the technician's statement that the scan belongs to its case (FN-SCN-03, FR-170). A CHECK keeps the two set together.

### Scan import (`0014_scan_import`, TSK-SCN-02-J)

The parse job's outcome on `geometry.scan` (FN-SCN-02):
- **`import_sha`**: the parsed mesh (`scan_original` artifact, jude-arr/1, F_file).
- **`file_format`**: the format detected from the content. **`import_report`**: counts, notices and the file-unit bounding box.
- **`reject_reason`**: the catalogued code of a refused file.
- **CHECKs:** status `parsed` has an `import_sha` and no reason; status `rejected` has a reason and no `import_sha`.

### Audit filter indexes (`0013_audit_filter_indexes`, TSK-AUD-04-B)

- **Indexes** on `audit.audit_event` `(case_id, at_utc)`, `(user_id)` and `(type)`, for the admin's audit view (FN-AUD-04). They change no row and leave the hash chain untouched.

### Actor references (`0005_user_references`, TSK-IAM-05-B)

Every actor column references `governance."user"(id)`. That covers each `uuid` column named `*_by`, plus `ops.job.requested_by` and `ops.idempotency_key.user_id` (22 foreign keys). Two rules make this safe:
- accounts are never deleted, only deactivated (SEC-19);
- `app_rw` has no DELETE on `governance."user"`.

`audit.audit_event.user_id` has **no** foreign key:
- the audit record's integrity rests on its hash chain alone;
- it also records actors that are not accounts (`user_id` NULL, role `system`).

Test fixtures that insert rows must create the account first. The integration conftest offers `seed_user` for this.

### Design version states (`0007_design_version_states`, TSK-REV-06-A)

`jude_api.domain.rev.states` is the single authority for status changes (FN-REV-06). The database is the backstop:
- **CHECK** over the eight statuses: `draft`, `saved`, `reviewed_pass`, `reviewed_fail`, `approved`, `rejected`, `exported`, `superseded`.
- **Trigger `geometry.design_version_guard`:**
  - a version is inserted as `draft` only;
  - a status change must be an allowed pair (the same pairs as the Python table; a unit test compares them);
  - outside `draft`, every column except `status` is frozen (INV-03).
- **CHECK** that a version outside `draft` and `superseded` has `params_sha` and `geometry_sha`.
- **One open draft per design** (partial unique index). An edit of a non-draft creates draft n+1 with parent n (FR-091).

Violations raise SQLSTATE `P0001` with the prefix `ILLEGAL_STATE`.


### Case integrity hold (`0008_case_integrity_hold`, TSK-BLB-02-A)

When a blob of a case is missing from storage or fails its hash check, FN-BLB-02 sets the case read-only:
- **Columns** `clinical."case".integrity_hold_at` (UTC) and `integrity_hold_sha` (the missing blob). A CHECK keeps the two set together or not at all.
- **Effect:** `authz.ensure_case_writable` refuses changes with 409 `CASE_INTEGRITY_HOLD`, as it refuses archived cases with `CASE_ARCHIVED`. Reads stay allowed.
- **Recording:** each linked case gets a `blob.integrity_failed` audit event, committed with the hold.
- **Lifting a hold** is an administrative action of a later task.
### Consent reference versions (`0012_consent_ref_versions`, TSK-CAS-04-B)

The consent document stays outside Jude; `clinical.consent_ref` keeps its reference as evidence of the lawful basis before any scan upload (SEC-12, FN-CAS-04).
- **Versions:** `version` 1, 2, … per case (`UNIQUE (case_id, version)`). Every change is a new row, and the highest version is the current one.
- **`reference`** is the document ID (the API limits it to 64 characters); **`document_date`** is the date on the document.
- **`scopes`** is a non-empty `text[]` subset of `care`, `internal_qa`, `model_development` and `external_sharing` (CHECKs). The API also refuses repeats (INVALID_SCOPE). `care` makes the case eligible for scan upload (else CONSENT_REF_MISSING).
- **Replaces** the baseline's single `scope` text, whose values were never defined; the table had no writer before.

### Configuration decision (`0011_config_decision`, TSK-CFG-03-B)

A controlled change published while `second_person_config_approval` is on waits as `pending_approval` until another technician decides (FN-CFG-03). `governance.config_version` gains four columns:
- `base_version`: the version that was active when this one was published. Approval needs it to still be active, else 409 `VERSION_CONFLICT`: the pending document would drop the changes of a later publication.
- `decided_by` and `decided_at`: who approved or refused, and when. A CHECK keeps them set together.
- `decision_reason`: the reviewer's reason. It is required to refuse (API rule), and may only be set with a decision (CHECK).
- **States:** an approved version becomes `active` and the previous one `superseded`; a refused one becomes `refused` and stays inactive. The publisher cannot decide on their own version (403 `SELF_APPROVAL_FORBIDDEN`).

### Configuration draft (`0010_config_draft`, TSK-CFG-01-B)

- **`governance.config_draft`** holds the one open draft the technician edits before publication (FN-CFG-01 / FN-CFG-02). A unique index on a constant allows a single row.
- `base_version` is the active version it was copied from, or NULL for an empty draft. `document` is a whole config/1 document, validated by the API on every edit.
- `revision` increases with every edit and is the draft's ETag for If-Match.
- `app_rw` may delete the row: publication or discard removes the draft.
- Draft edits are not audited; publication is.

### Test-only release guard (`0009_test_only_release_guard`, XC-WSK-01)

- **The FN-CFG-07 stub of the walking skeleton (IDR-31).** A trigger on `governance.export` refuses `released = true` when the export's approval was given under a `test_only` configuration version. The refusal names `TEST_ONLY_VALUE`.
- Such an export can still be recorded unreleased. That is how the walking skeleton proves the export path without ever releasing test-only work.

### Idempotency replay (`0006_idempotency_replay`, TSK-API-01-A)

`ops.idempotency_key` gains two columns:
- `request_sha`: SHA-256 of method, path and body. The same key with another request is refused.
- `body_bytes`: the exact response bytes, so a replay is byte-identical. jsonb reorders keys and cannot guarantee that.

A CHECK ties `body_sha` to `sha256(body_bytes)`. `body` keeps the parsed JSON for queries. The rows have no expiry yet; a clean-up job (app_rw has DELETE) can follow when retention is decided.

### Enumerations without a CHECK yet

The full value set of these columns is not in the repository. Each is `text NOT NULL`, and the owning task adds the CHECK:

| Column | Value set lives in | Owning task |
|---|---|---|
| `geometry.scan.status` | FN-SCN (so far `uploaded`, `parsed`, `rejected`, `unit_confirmed`) | FN-SCN |
| `governance.config_version.state` | — | FN-CFG |
| `geometry.measurement_value.provenance_class` | DATA-13 | — |

## Roles and grants (least privilege, IDR-07)

All four roles are `NOLOGIN` groups. The migration creates no login users and contains no credentials. Each deployment creates its own login users and grants them membership: the API user gets `app_rw` + `audit_append`, the worker user gets `worker_rw`.

The API works as `app_rw`. The audit service (`jude_api.platform.aud`, FN-AUD-01) switches to `audit_append` only for the append itself:
- it takes a transaction advisory lock, which serialises appends;
- it runs `SET LOCAL ROLE audit_append` and calls `audit.append_event`;
- it switches back to `app_rw`.

Everything happens in the caller's transaction, so a rollback removes the event. Migration `0002_audit_ui_session` adds `audit_event.ui_session_id` (DATA-19, outside the hashed core) and the trailing `p_ui_session_id` parameter of `append_event`.

| Role | clinical, geometry, governance, data, ops | audit |
|---|---|---|
| `app_rw` | SELECT, INSERT, UPDATE. DELETE only on `geometry.operation`, `geometry.landmark` and `ops.idempotency_key`. No UPDATE on the immutable tables: `data.artifact`, `geometry.landmark_history`, `geometry.measurement_value`, `geometry.validity_report`, `governance.measurement_definition`. | none |
| `worker_rw` | `ops.job` SELECT, UPDATE; `governance.config_version` and `governance.deployment` SELECT (0019) | none |
| `audit_append` | none | SELECT, INSERT on `audit_event` and `audit_summary`; SELECT on `chain_head`; EXECUTE on `audit.append_event` |
| `admin_ro` | SELECT | SELECT |

`PUBLIC` gets nothing: no schema usage and no EXECUTE on the audit functions. No role has TRUNCATE.

## Audit chain (FN-AUD-06, IDR-06, ALG-58)

- **`audit.append_event(...)`** is a `SECURITY DEFINER` function with `search_path` pinned. It does five things:
  1. Locks `chain_head`.
  2. Requires `seq = last_seq + 1` and `prev_hash = last_hash`; otherwise it raises `40001`.
  3. Inserts the core row.
  4. Inserts the summary row, if one is given.
  5. Moves the chain head.
- **Hash computation stays with the caller.** IF-08 / FN-AUD-01 computes `hash = SHA-256(prev_hash ‖ JCS(core))`; the database stores it and enforces continuity.
- **The core rows of `audit_event` cannot be changed by any role.** A trigger refuses UPDATE, DELETE and TRUNCATE with SQLSTATE `P0001`; for non-owner roles the missing grants fail first with `42501`.
- **`audit_summary` is the erasable part.** Erasure uses the privileged purge credential of FN-CAS-08, which this migration does not create.
- **CI check (TSK-AUD-06-C, CI-FN-AUD-06):** [`tools/contract/audit_immutability.py`](../../tools/contract/audit_immutability.py) keeps these rules from regressing.
  - Contract stage: no `/audit*` path offers PUT, PATCH or DELETE, in `openapi.json` or in the live routes; POST only for `/api/v1/audit/verify` (FN-AUD-03, appends only). Mutate requests to the audit paths answer 403/404/405. Shipped code outside `migrations/` holds no SQL that updates, deletes, truncates, alters or re-grants an `audit.*` table.
  - Integration stage ([test_audit_immutability_db.py](tests/integration/test_audit_immutability_db.py)): no application role, no API login and not PUBLIC has UPDATE, DELETE, TRUNCATE or column UPDATE on an `audit` table or owns one; the BEFORE UPDATE/DELETE/TRUNCATE triggers are enabled; `append_event` is the only SECURITY DEFINER function, with a pinned `search_path` and EXECUTE for `audit_append` alone.
  - A later migration that breaks one of these fails CI. Against a deployed database: `python tools/contract/audit_immutability.py --db-url URL --app-login <api login>`.

## Invariants enforced in the database

| Rule | How it is enforced |
|---|---|
| Case ID format `J-` + 8 Crockford base32 characters (FN-CAS-01) | CHECK. No identity columns exist (DATA-10); a test checks this. |
| SHA-256 columns | `char(64)` with a lowercase-hex CHECK |
| Frame is rigid with no reflection (DS-06, INV-06) | `|det − 1| ≤ 1e-9`; the stored `det` must equal the determinant computed from `matrix` (`geometry.rotation_det`); bottom row exactly `0 0 0 1`; 16 finite values |
| Approval binds the version's geometry hash (INV-04) | Composite FK `(design_version_id, geometry_sha)` → `design_version(id, geometry_sha)` |
| An approval has a prescription (FR-182) | `prescription_sha NOT NULL` |
| Export released ⇒ re-import passed and STL + manifest hashes present (FR-102/103) | CHECK |
| Artifact | kind and bucket from DS-19; `prescription_file` ⇔ bucket `prescriptions`; one row per (case, sha) (INV-01) |
| Measurement value has a definition id + version (INV-05) | FK to `governance.measurement_definition` |
| No severity, threshold or grade fields (FR-045) | No such columns exist; a test checks this |
| Measurement value is computed or carries a reason | `value` or `not_computed_reason`, exactly one |
| Job type and status (IF-02, DS-17) | Type is versioned (`regenerate.v1`); status from DS-17; `running` needs lease + worker; terminal ⇔ `finished_at`; `failed` needs `error_code`. Partial indexes for claim and reaper. |
| Configuration | At most one `active` version |
| Formula and rules (IDR-02/03) | `formula_type`, `contour_selection_rule`, `diagonal_centre_rule`, `angle_reference_axis` checked against their sets |

The migration defaults no clinical, threshold or production value (DEC-029). The only defaults are timestamps, generated IDs, `attempts = 0`, `regen_failed = false`, `reapproval_required = false` and an empty `parent_shas`.
