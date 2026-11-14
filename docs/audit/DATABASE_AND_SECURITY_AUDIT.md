# Database and Security Audit

> Audit date: 2026-11-06 · Scope: `supabase/migrations/*` (10 files), `backend/scripts/migrate_head_landmarks.sql`, `backend/app/core/*`, all routers, Storage usage in frontend.
> **CONFIRMED-SCHEMA** = code contradicts migrations. Production schema was **not** inspected (no DB access in this audit); the live DB may have drifted (manual Dashboard edits). Each such finding lists a verification query.

## 1. Tenancy model — decided vs implemented

**PO decision Q1:**
- The clinic is the tenant: `clinic_id` on every table with patient data, and RLS on every table.
- Roles: `technician` can read, create, edit and export within their own clinic. `clinic_admin` manages staff and protocol settings.
- The platform admin has **no** default access to patient data.
- No multi-clinic users in the MVP.

**Implemented:**
- `clinic_id` exists only on `patients` (nullable) and `user_profiles`. Child tables reach the clinic through joins in RLS subqueries.
- The role CHECK is `('technician','admin')`, not `clinic_admin` (DB-10).
- The backend bypasses RLS completely (SEC-02).

## 2. Policy matrix (from migrations)

| Table | RLS | SELECT | INSERT | UPDATE | DELETE | clinic_id column |
|---|---|---|---|---|---|---|
| clinics | ✅ | own | — | — | — | (is tenant) |
| user_profiles | ✅ | self | — | self | — | ✅ |
| patients | ✅ | clinic | clinic | clinic | — | ✅ nullable |
| scans | ✅ | clinic (join) | clinic (join) | — | — | ❌ |
| projects | ✅ | clinic (join) | clinic (join) | clinic (join) | — | ❌ |
| project_versions | ✅ | clinic (join) | clinic (join) | — | — | ❌ |
| trim_lines | ✅ | clinic (join) | clinic (join) | — | — | ❌ |
| head_measurements | ✅ | clinic (join) | clinic (join) | — | — | ❌ |
| head_landmarks | ✅ | clinic (join) | ALL (USING also as CHECK) | ALL | ALL | ❌ |
| head_zones | ✅ | clinic (join) | clinic | clinic | clinic | ❌ |
| storage `scan-files` | — | **any authenticated** | **any authenticated** | — | — | path not scoped |
| *(stray script)* head_landmarks | — | `using (true)` | `with check (true)` | `using (true)` | — | — |

## 3. Access-control trace — `GET /patients/{id}` (end to end)

1. **Browser:** `api.patients.get(token, id)` sends a Bearer token (`lib/api.ts:274-279`).
2. **FastAPI:** route `get_patient(patient_id)` has **no `Depends(get_current_user)`** (`api/patients.py:43-47`), so the token is never validated. A request with no token gets the same result.
3. **Service:** `get_patient_service` runs `select * from patients where id = ?` on the singleton client created with `SUPABASE_SERVICE_KEY` (`core/database.py:15-24`).
4. **PostgREST:** the service role has `BYPASSRLS`, so the clinic policies are not evaluated.
5. **Result:** any patient's card (birth date, notes, anthropometric data) is returned to **anyone who knows or guesses the UUID**.

Even for authenticated routes (for example `GET /patients`), step 3 applies, so a user of clinic A receives the patients of clinic B.

---

### SEC-01 — Unauthenticated endpoints expose and mutate patient data
**Severity:** Critical · **Status:** CONFIRMED-CODE
- **Location:** `api/patients.py:25-29,43-47`; `api/projects.py:49-85`; `api/scans.py:162-180`; `api/landmarks.py:82-115`; `api/geometry.py:60,131,231,347,445,494`; `api/trim_lines.py:25-92`
- **Evidence:** These route functions have no `CurrentUser = Depends(get_current_user)` parameter:
  - `POST /patients`, `GET /patients/{id}`
  - `POST /projects`, `GET /projects/{id}`, `PATCH /projects/{id}`, `GET /projects/{id}/versions`, `POST /projects/{id}/versions`
  - `GET /scans/{id}`, `GET /scans/{id}/landmarks`
  - all six `/geometry/*` endpoints
  - `POST /trim-lines`, `GET /trim-lines/{version_id}`

  The only test for a 401 response covers `POST /scans/{id}/measurements` (`tests/test_head_measurements.py:244-259`).
- **Actual:** Anonymous read access to patients, projects, scans (including storage paths) and landmarks. Anonymous writes: create patients and projects, change the workflow state, create versions, write trim lines, upload derived meshes via smoothing and convert-units, and trigger CPU-heavy computation.
- **Expected (AGENTS.md):** «Никогда не пропускай защиту эндпоинтов». PO Q1 requires clinic-scoped access.
- **Impact:** A confidentiality and integrity breach of health-related data about minors, and denial of service.
- **Recommendation:**
  - Declare `dependencies=[Depends(get_current_user)]` at the `APIRouter` level for every router, with an explicit allow-list for `/health`.
  - Add a test that walks `app.routes` and asserts that every non-health route returns 401 without a token.
- **Dependencies:** SEC-02 (authentication alone does not give isolation), FE-03 (frontend calls without headers will start failing).
- **Regression risk:** Medium. Unmounted UI tools send no auth headers; fix them together.

### SEC-02 — Service-role client used for all user traffic; no tenant filtering
**Severity:** Critical · **Status:** CONFIRMED-CODE
- **Location:** `core/config.py:20-23`, `core/database.py:15-24`; `services/patient.py:68-88`; `services/project.py:26-53`; every router
- **Evidence:**
  - There is a single module-level client built with `SUPABASE_SERVICE_KEY`.
  - No query filters by the user's clinic.
  - The docstrings say «Supabase RLS ограничивает доступ клиникой пользователя» (`api/head_measurements.py:81,156`), which is false while the service key is in use.
  - AGENTS.md says «тесты с service_role обходят RLS намеренно», yet production code does the same.
- **Actual:** RLS is decorative for API traffic.
- **Expected (PO Q1):** RLS on every table, tenant = clinic, and no platform-admin access to patient data.
- **Impact:** Complete loss of multi-tenant isolation.
- **Recommendation:**
  - Create a request-scoped Supabase client with the anon key plus the user's JWT (`postgrest.auth(token)`), so RLS is enforced.
  - Restrict the service-role client to the worker and to administrative migrations, behind a separate module.
  - Add integration tests on local Supabase (TEST-02, TEST-05).
- **Dependencies:** DB-05 (missing UPDATE/DELETE policies would break current writes), DB-10/11, SEC-05.
- **Regression risk:** High. Several current writes (scan status update, versions insert) need new policies or must move to the worker.

### SEC-03 — Storage bucket readable and writable by any authenticated user
**Severity:** Critical · **Status:** CONFIRMED-SCHEMA
- **Location:** `supabase/migrations/20260720124500_scan_files_bucket.sql:9-19`; `frontend/app/upload/page.tsx:168` (path `${patientId}/${file.name}`); `features/helmet/HelmetScreen.tsx:202-205`; `services/versioning.py:80` (`processed/{project_id}/…`); `api/scans.py:114` (`previews/preview_{scan_id}…`)
- **Evidence:** The policies check only `bucket_id = 'scan-files'`, with no path predicate. Paths are predictable from patient, project and scan UUIDs, which the unauthenticated API (SEC-01) returns.
- **Impact:**
  - Cross-clinic download of head scans.
  - Overwriting another clinic's files is limited (the upload uses `x-upsert:false`), but a direct API call can use upsert.
  - Arbitrary uploads.
- **Recommendation:**
  - Use the path layout `clinic/{clinic_id}/patient/{patient_id}/scan/{scan_id}/{original|preview|versions}/…`.
  - Write policies with `(storage.foldername(name))[2]::uuid in (select clinic_id from user_profiles where user_id = auth.uid())`.
  - Restrict update and delete to the worker.
  - Prefer short-lived signed URLs issued by the API.
- **Verification query:** `select policyname, definition from pg_policies where schemaname='storage';`
- **Dependencies:** SEC-05 (clinic must be known), BL-05 (upload path changes).
- **Regression risk:** Medium. Existing objects need to be moved, or a compatibility policy added.

### SEC-04 — SSRF via client-controlled `file_url`
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `schemas/scan.py:19`; `api/scans.py:45-53,75-77`; `services/mesh_loader.py:58-82`
- **Evidence:** `file_url` is a free string. If it starts with `http://` or `https://`, the backend runs `httpx.Client().get(file_url)`, both in the background task and on every geometry call.
- **Impact:**
  - The server can be made to request internal addresses such as cloud metadata endpoints or internal services.
  - It will load large or malicious payloads.
  - This is reachable by authenticated users, and through other `/geometry/*` routes by anyone, once a scan row exists.
- **Recommendation:** Accept only storage object keys that match the expected path pattern. Reject external URLs, or allow-list hosts and enforce size and time limits.
- **Dependencies:** SEC-03 (path layout).
- **Regression risk:** Low.

### SEC-05 — Tenancy and roles not provisioned end to end
**Severity:** High · **Status:** CONFIRMED-CODE + CONFIRMED-SCHEMA
- **Location:** `services/patient.py:40`; `frontend/lib/patients.ts:64-74`; `core/auth.py:25-36,75-84`; migrations (no trigger on `auth.users`, no insert policy on `user_profiles`/`clinics`)
- **Evidence:**
  - `clinic_id` is taken from the client payload. The UI never sends it, so patients are created with `clinic_id = NULL`. Under RLS, `NULL in (…)` never matches, so these rows would be invisible to everyone.
  - Nothing creates `user_profiles` rows, so `role` resolves to `None`.
  - `require_role` is defined but never used.
- **Expected (PO Q1):** The clinic is derived from the authenticated user, never from the payload. Roles are `technician` and `clinic_admin`.
- **Recommendation:**
  - Resolve `clinic_id` server-side from `user_profiles`.
  - Make `patients.clinic_id NOT NULL`, after a backfill.
  - Provision profiles through a clinic-admin invite flow.
  - Apply `require_role("clinic_admin")` to staff and protocol endpoints.
- **Verification query:** `select count(*) from patients where clinic_id is null; select count(*) from auth.users u left join user_profiles p on p.user_id=u.id where p.user_id is null;`
- **Dependencies:** DB-10, DB-11.
- **Regression risk:** Medium (data backfill).

### SEC-11 — Stray SQL with permissive policies
**Severity:** Low (High if it was applied) · **Status:** CONFIRMED-CODE
- **Location:** `backend/scripts/migrate_head_landmarks.sql:19-34`
- **Evidence:** It contains `using (true)` and `with check (true)` policies for `authenticated`. Postgres combines permissive policies with OR, so if this script was run, any user can read and write all landmarks regardless of the clinic policies.
- **Verification query:** `select policyname from pg_policies where tablename='head_landmarks';`. Look for «Authenticated users can …».
- **Recommendation:** Delete the script. If the policies exist in the DB, drop them in a new migration.
- **Regression risk:** Low.

### SEC-12 — No audit log for patient-data access and export
**Severity:** High · **Status:** CONFIRMED-CODE (requirement gap)
- **Expected (PO Q10):** The audit log records reads and exports of patient data: who, what and when.
- **Actual:** There is no audit table, no middleware, and `project_versions.author_id` is never set.
- **Recommendation:**
  - Add an append-only `audit_events(id, clinic_id, user_id, action, entity, entity_id, at, meta)` table, insert-only for the service role and select-only for `clinic_admin`.
  - Write to it from the service layer for read, export, delete and anonymise actions.
- **Dependencies:** SEC-02, BE-03.
- **Regression risk:** None.

### SEC-13 — Free-text fields may carry identifying data
**Severity:** Medium · **Status:** ASSUMPTION
- **Location:** `patients.notes`, `patients.anthropometric_data`, scan file names (`upload/page.tsx:168` keeps the original file name, which often contains the patient's name).
- **Expected (PO Q10):** Pseudonyms only; the clinic keeps the mapping. Synthetic data only until a contract is signed.
- **Recommendation:**
  - Rename uploaded objects to UUIDs.
  - Add UI warnings and length limits on notes.
  - Document the policy.
  - Optionally add PII heuristics on save.
- **Regression risk:** Low.

---

### DB-01 — `scans.preview_mesh_url` / `preview_face_count` missing from migrations
**Severity:** Critical · **Status:** CONFIRMED-SCHEMA
- **Location:** `api/scans.py:152-157`; `schemas/scan.py:57-58`; no migration adds these columns.
- **Actual:** When a preview is produced (meshes with ≤ 50k faces, see GEO-06), the update includes the unknown columns. PostgREST rejects it, the error is caught and printed (`:158-159`), and `validation_status` stays `pending` forever.
- **Verification query:** `select column_name from information_schema.columns where table_name='scans';`
- **Recommendation:** Add a migration with `alter table scans add column if not exists preview_mesh_url text, add column if not exists preview_face_count integer;`. Also make the status update independent of the preview update.
- **Dependencies:** GEO-06, BE-05.
- **Regression risk:** Low.

### DB-02 — `scans.scan_source` CHECK rejects the values the UI sends
**Severity:** High · **Status:** CONFIRMED-SCHEMA
- **Location:** `20260719120315_initial_schem.sql:36` allows `('patient_direct','cast_negative')`. `schemas/scan.py:23` and `app/upload/page.tsx:276-278` use `patient_direct | structured_light | photogrammetry`.
- **Actual:** Choosing «Структурированный свет» or «Фотограмметрия» makes the insert fail (23514), which the user sees as a 502 «Не удалось сохранить скан». The file has already been uploaded, so it is orphaned.
- **Recommendation:** A migration that replaces the CHECK and removes `cast_negative` (PO Q12).
- **Regression risk:** Low.

### DB-03 — `project_versions.author_type` CHECK rejects `'algorithm'`
**Severity:** High · **Status:** CONFIRMED-SCHEMA
- **Location:** `initial_schem.sql:57` allows `('human','ai')`; `api/geometry.py:536` writes `'algorithm'`; `services/versioning.py:99-116` uploads the file first, then inserts.
- **Actual:** `convert-units` always fails with a 502, after uploading an orphan STL to `processed/…`.
- **Recommendation:** Align the enum to `human | algorithm` (add `ai` only if it's needed), and insert the row before or atomically with the upload, or clean up on failure.
- **Regression risk:** Low.

### DB-04 — Conflicting `head_landmarks` definitions; migrations not reproducible
**Severity:** High · **Status:** CONFIRMED-SCHEMA
- **Location:** `20261026000100_enable_rls_all_tables.sql:5-14` (no `source`, nullable coordinates, `landmarks_data`, `updated_at`) vs `backend/scripts/migrate_head_landmarks.sql:4-14` (`source NOT NULL`, NOT NULL coordinates). The API writes `source` (`api/landmarks.py:62`) and `LandmarkRead` requires it (`schemas/landmark.py:76`).
- **Actual:** On a DB built only from `supabase/migrations`, `PUT /scans/{id}/landmarks` fails with an unknown-column error. The production DB probably had the script applied by hand, which is schema drift.
- **Verification query:** `\d head_landmarks`
- **Recommendation:**
  - Write one reconciling migration (`add column if not exists source …`, set NOT NULL after a backfill).
  - Delete the script.
  - Add a CI job that applies all migrations to an empty local Supabase and runs the integration tests.
- **Regression risk:** Low.

### DB-05 — Missing UPDATE/DELETE policies
**Severity:** Medium · **Status:** CONFIRMED-SCHEMA
- **Evidence:** No UPDATE on scans, project_versions, trim_lines, head_measurements or clinics. No DELETE anywhere except head_zones and head_landmarks.
- **Impact:** Once SEC-02 is fixed, validation status updates, protocol settings and patient deletion (PO Q10) cannot work for user-scoped clients.
- **Recommendation:**
  - Define the full CRUD matrix per role.
  - Keep validation and status updates in the worker (service role).
  - Restrict deletion to `clinic_admin`, implemented as anonymisation (PO Q10).
- **Regression risk:** Low.

### DB-06 — Missing indexes for FK and RLS joins
**Severity:** Medium · **Status:** CONFIRMED-SCHEMA
- **Evidence:** No indexes on `scans.patient_id`, `projects.patient_id`, `projects.scan_id`, `project_versions.project_id`, `project_versions.parent_version_id`, `trim_lines.version_id`, `patients.clinic_id` or `user_profiles.clinic_id`. Only head_measurements, head_zones and the head_landmarks unique key are indexed. The policies call `auth.uid()` per row instead of `(select auth.uid())`.
- **Impact:** RLS subqueries scan whole tables as data grows.
- **Recommendation:** Add the indexes, and rewrite the policies with `(select auth.uid())` or a `SECURITY DEFINER` helper `current_clinic_id()`.
- **Regression risk:** None.

### DB-07 — Referential and business integrity gaps
**Severity:** Medium · **Status:** CONFIRMED-CODE + SCHEMA
- **Evidence:**
  - A measurement's `patient_id` can differ from `scans.patient_id` (`api/head_measurements.py:86-88`; there's no composite FK).
  - `trim_lines` has no `unique(version_id, line_type)`, and every save inserts a new row.
  - Multiple root versions are possible (`create_initial_project_version_service` can be called repeatedly).
  - A project can be created on a `pending` or `invalid` scan.
  - `project_versions.author_id` is never set.
  - `updated_at` columns are never maintained.
- **Recommendation:**
  - Composite FKs or check triggers.
  - A unique partial index `on project_versions(project_id) where parent_version_id is null`.
  - Trim-line upsert semantics.
  - `author_id` from the JWT.
  - An `updated_at` trigger.
- **Regression risk:** Low–Medium (existing duplicates must be cleaned up first).

### DB-08 — AFO legacy artefacts (approved for removal, PO Q12)
**Severity:** Low · **Status:** CONFIRMED-SCHEMA
- **Evidence:**
  - `projects.afo_type` with default `posterior_leaf_spring` (`initial_schem.sql:47`), and the alias logic in `schemas/project.py:23-58,90-121`.
  - Legacy trim types `proximal/ankle/distal`, and `cast_negative`.
  - Foot-related comments (`initial_schem.sql:26,42,69`).
  - Duplicate `created_at` migrations (`20260725153820`, `20260725205500`) and the filename typo `initial_schem`.
- **PO decision Q12 (confirmed):** drop all AFO legacy values and columns.
- **Recommendation:**
  1. Data migration with the mapping decided under Q12a: `proximal→forehead`, `ankle→ear_cutout`, `distal→lower_edge` (the aliases in `schemas/trim_line.py:8-11` and `api/trim_lines.py:30`). Set `geometry_data.needs_regeneration = true` on every migrated row, because stored curves are unreliable (GEO-01, GEO-02).
  2. Tighten the CHECK.
  3. Drop `afo_type` once the frontend no longer reads `helmet_type`/`afo_type`.
- **Regression risk:** Medium (data migration).

### DB-09 — No deletion, anonymisation or retention model
**Severity:** Medium (escalated by PO Q10) · **Status:** CONFIRMED-SCHEMA
- **Evidence:** FKs default to NO ACTION, except cascades on landmarks and zones. There are no delete endpoints and no anonymisation routine.
- **Expected (PO Q10):** On-request deletion means physically deleting the files and anonymising the rows. The retention period is undefined **[ЮРИСТ]**.
- **Recommendation:**
  - A worker job `erase_patient(patient_id)`: delete storage objects, null or replace identifying columns, keep non-identifying measurement aggregates if legal review allows, and write an audit event.
- **Regression risk:** Low.

### DB-10 — Role enum does not match decided roles
**Severity:** Medium · **Status:** CONFIRMED-SCHEMA
- **Evidence:** `user_profiles.role check (role in ('technician','admin'))` (`initial_schem.sql:14-15`).
- **Expected (PO Q1):** `technician` and `clinic_admin`. The platform admin is not a clinic role and has no patient-data access.
- **Recommendation:** Migrate `admin → clinic_admin`. Keep any platform-operator role outside `user_profiles`.

### DB-11 — `clinic_id` only on `patients`
**Severity:** Medium · **Status:** CONFIRMED-SCHEMA
- **Expected (PO Q1):** «clinic_id во всех таблицах с данными пациентов» (`clinic_id` on every table with patient data).
- **Recommendation:**
  - Add `clinic_id NOT NULL` to scans, projects, project_versions, trim_lines, head_landmarks, head_measurements, head_zones and audit_events.
  - Fill it via a trigger from the parent and enforce consistency with a composite FK.
  - Simplify the policies to `clinic_id = current_clinic_id()`.
- **Regression risk:** Medium (backfill).

### DB-12 — No storage for clinic protocol settings
**Severity:** Medium · **Status:** CONFIRMED-SCHEMA
- **Expected (PO Q2, Q3, Q8):** `clinics.settings` stores thresholds, CVAI denominator, diagonal angle and correction limits, edited by `clinic_admin` and approved by the lead specialist.
- **Recommendation:**
  - Add `clinics.settings jsonb not null default '{}'` with a JSON-schema validation function.
  - Version the settings (`protocol_version`) so that each measurement can reference the protocol in force.

### DB-13 — Landmarks and zones are not versioned
**Severity:** Medium · **Status:** CONFIRMED-SCHEMA
- **Evidence:** `head_landmarks.scan_id` is unique, so there is one set per scan. `head_zones.project_id` gives one set per project.
- **Expected (PO Q7):** Each version holds a snapshot of landmarks, zones and trim lines. History is linear; rollback creates a new version, and old versions are never deleted.
- **Recommendation:** Add `version_id` to landmarks and zones, or a `version_snapshot jsonb`, with copy-forward on each new version, and make versions immutable (no UPDATE policy).
- **Dependencies:** GEO-04, CLIN-06.
- **Regression risk:** Medium.

## 4. JWT validation summary
- The token is validated remotely through `auth.get_user` (SEC-06). Audience, issuer and expiry are checked by Supabase, not locally.
- The role is loaded from `user_profiles` with the service key; the clinic is **not** loaded.
- No route checks roles.

## 5. Service-role usage inventory
| Where | Justified? |
|---|---|
| `core/database.get_supabase` for all API requests | ❌ — replace with user-scoped client (SEC-02) |
| Background validation (`api/scans.py:82-159`) | ✅ as a worker operation (move out of API process) |
| `services/versioning.py` uploads | ⚠️ acceptable in worker; must check caller's clinic first |
| `backend/scripts/seed_test_scan.py`, `fetch_ids.py` | ✅ dev-only; must never target production (PO Q10: synthetic data only) |
