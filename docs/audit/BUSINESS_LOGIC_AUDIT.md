# Business Logic Audit — Workflow Traces

> Audit date: 2026-11-06 · Each of the 12 workflows was traced from UI action → API → DB/geometry, using source only.
> PO decisions referenced as **Q1…Q12** (see [BUGS_AND_RISKS § Product-owner decisions](BUGS_AND_RISKS.md#product-owner-decisions)).

## Workflow status overview

| # | Workflow | Reachable from UI | Works end-to-end | Blocking findings |
|---|---|---|---|---|
| 1 | Authentication | ✅ | ⚠️ (token not refreshed) | SEC-10, SEC-05 |
| 2 | Patient creation | ✅ | ⚠️ (no clinic_id) | SEC-01, SEC-05, BL-06 |
| 3 | Patient management | partial (list, card) | ⚠️ | BL-06, SEC-02 |
| 4 | Scan upload | ✅ | ❌ for 2 of 3 scan sources | DB-02, BL-05, SEC-03 |
| 5 | Scan validation | background only | ❌ (can stick in `pending`; normal scans rejected) | DB-01, GEO-06, GEO-07, GEO-05 |
| 6 | Scan visualization | ✅ | ⚠️ (full-res original only) | FE-04, GEO-03 |
| 7 | Head measurements | ✅ (step 3) | ❌ results wrong for off-centre scans; history client-asserted | GEO-01, CLIN-02 |
| 8 | Project creation | ✅ (auto on upload) | ⚠️ before validation; no initial version | BL-04, BL-05 |
| 9 | Trim line editing | ❌ (not mounted) | ❌ (curve corrupted) | BL-03, GEO-02, FE-02 |
| 10 | Local geometry correction | ❌ (step 4 stub; tool not mounted) | ❌ | BL-02, BL-03, GEO-08, GEO-04 |
| 11 | Project versioning | ❌ | ❌ (versions don't chain) | BL-04, GEO-04, DB-13 |
| 12 | Saving / retrieving versions | ❌ | ❌ | BL-04, GEO-04 |

E2E scenarios approved for Playwright (P4): **S1 primary intake** = workflows 1–8; **S2 design** = 7–12; **S3 follow-up visit** = 2, 4–7 with a history comparison.

## Wizard state machine (as implemented)

```mermaid
stateDiagram-v2
  [*] --> S1_Scan
  S1_Scan --> S2_Landmarks : always
  S2_Landmarks --> S3_Analysis : landmarks row has 3 points
  S3_Analysis --> S4_Correction : workflow_state.asymmetry_calculated == true  ⟵ never set by UI (BL-02)
  S4_Correction --> S5_Shell : correction_done  (stub)
  S5_Shell --> S6_Export : shell_done (stub)
  S3_Analysis --> S2_Landmarks : confirm dialog if current_step ≥ 4
  note right of S3_Analysis
    PATCH /projects/{id} (unauthenticated) can set
    any current_step / workflow_state → bypass (BL-01)
  end note
```

---

## 1. Authentication
- **Trace:**
  - `app/login/page.tsx:25` calls `supabase.auth.signInWithPassword`.
  - The session is stored by supabase-js.
  - Each page calls `getSession()` and redirects to `/login` if there is none.
  - API calls carry `session.access_token`, and the backend runs `get_current_user` on some routes.
- **Missing states:**
  - There is no signup or invite flow, and no profile or clinic assignment (SEC-05).
  - No "no clinic assigned" state.
  - No handling of expired tokens (SEC-10).
  - Logout is client-side only.
- **Expected (Q1):** A user belongs to exactly one clinic, with role `technician` or `clinic_admin`.

## 2. Patient creation
- **Trace:**
  - `CreatePatientForm` calls `lib/patients.createPatient`, which calls `api.patients.create`.
  - The request is `POST /patients` (**no auth**, SEC-01).
  - The backend inserts with `clinic_id = payload.clinic_id`, which the UI never sends, so the row gets `NULL` (SEC-05).
- **Integrity:**
  - `anonymized_identifier` is **globally** unique (`initial_schem.sql:24`), so two clinics can't both use `P-2026-0001`. The 409 response also reveals that the identifier exists in another clinic.
  - The suggested identifier is `count + 1` (`lib/patients.ts:19-22`), which collides after deletions or under concurrent creation.
  - A future `birth_date` is accepted (CLIN-07).
- **Expected (Q10):** Pseudonyms only, with the mapping kept by the clinic.

### BL-06 — Patient management incomplete
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:**
  - No `PATCH` or `DELETE /patients/{id}`; no server-side search. `list_patients_service` doesn't order its results, so pagination is unstable.
  - `GET /projects` has no pagination (`services/project.py:26-53`).
  - The dashboard computes counts with direct fetches (`app/dashboard/page.tsx:78-84`).
- **Expected:**
  - Uniqueness per clinic: `unique(clinic_id, anonymized_identifier)`.
  - Update and erase per Q10.
  - Ordered, paginated lists.
- **Recommendation:** Add the endpoints together with the audit events (SEC-12), and use a server-generated per-clinic sequence for suggested identifiers.
- **Regression risk:** Low.

## 3. Patient management (card)
- **Trace:**
  - `app/patients/[id]/page.tsx:79-80` calls `api.patients.get` (unauthenticated route) and `api.projects.list(patientId)`.
  - `HeadDynamicsChart` loads `/patients/{id}/measurements`.
- **Issue:** Measurements are displayed with hardcoded severity bands, which contradicts Q2 (CLIN-01).

## 4. Scan upload

### BL-05 — Upload flow is non-transactional and ignores validation
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `frontend/app/upload/page.tsx:164-231`; `api/scans.py:30-79`; `services/project.py:56-122`; `features/helmet/HelmetScreen.tsx:563-565`
- **Evidence:**
  1. The file is uploaded to `scan-files/${patientId}/${file.name}` with `x-upsert:false`, so re-uploading a file with the same name fails with "already exists".
  2. `POST /scans` follows. For two of the three scan sources it fails (DB-02), leaving an orphaned file.
  3. `POST /projects` is called **immediately**. Validation is still `pending` and the project is created regardless. If this call fails, the scan row is orphaned.
  4. The success screen offers «Открыть проект». Nothing polls or displays the validation result.
  5. In the viewer, `invalid` scans are shown as «В обработке», because only `valid` gets the "Провалидирован" badge.
- **Expected:**
  - Upload, then register, then wait for validation, showing progress and errors.
  - A project can be created only on a `valid` scan.
  - Units are confirmed in one click (Q6).
  - Open-neck scans are accepted (Q5).
- **Impact:** Users design on invalid or unknown scans, and storage accumulates orphans.
- **Recommendation:**
  - Upload to a server-issued signed URL with a UUID name (SEC-03, SEC-13).
  - Use `POST /scans` as the single command, which enqueues validation.
  - The UI polls `GET /scans/{id}`, or subscribes via Supabase Realtime.
  - Create the project only once the scan is `valid`; the project then creates the initial mm version (Q6).
  - A cleanup job removes orphans.
- **Dependencies:** DB-01, DB-02, GEO-05, GEO-06, GEO-07, SEC-03.
- **Regression risk:** Medium.

## 5. Scan validation
- **Trace:** `BackgroundTasks` runs `process_scan_validation`: download → `validate_mesh` → `create_preview_mesh` → update `scans`.
- **Defects:**
  - It can stick in `pending` (DB-01).
  - The preview is never produced for > 50k faces (GEO-06).
  - Watertightness is required, so normal open-neck scans are rejected (GEO-07, Q5).
  - m/cm scans are rejected before units detection (GEO-05).
  - The job is lost on a restart (BE-05).
- **Missing states:** `processing`, `failed` (system error, as distinct from `invalid`), `needs_units_confirmation`, `auto_repaired` (Q5 requires showing the changes).

## 6. Scan visualization
- **Trace:** `HelmetScreen` downloads the original file with the user JWT and passes a `File` to `ModelViewer`, which centres it.
- **Issues:**
  - Full-resolution download (FE-04).
  - The coordinate frame differs from the backend's (GEO-01).
  - The heatmap fails for STL (GEO-03).
  - Version meshes are never shown (GEO-04).

## 7. Head measurements
- **Trace:**
  - Step 2: landmarks clicked in the viewer frame are saved with `PUT /scans/{id}/landmarks` (authenticated).
  - Step 3: `POST /geometry/head-metrics` (no auth) computes on the original file. «Сохранить замер» posts the client's numbers to `/scans/{id}/measurements`.
- **Defects:**
  - Wrong frame (GEO-01).
  - Client-asserted, incomplete provenance (CLIN-02).
  - The denominator differs from the Q3 default (CLIN-03).
  - Unit errors for non-mm scans (GEO-05).
  - Landmark edits don't invalidate saved measurements (CLIN-06).

## 8. Project creation

### BL-04 — Initial project version is never created
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `api/projects.py:77-85` (`POST /projects/{id}/versions` exists); `lib/api.ts:370-375` (GET only); `features/helmet/HelmetScreen.tsx:172-189` (loads versions; an empty list is ignored)
- **Evidence:** No frontend code calls the POST, and project creation doesn't create a version.
- **Actual:**
  - Every project has zero versions.
  - Trim lines, smoothing and convert-units need a `version_id` and cannot run.
  - «Итерация» is never displayed.
- **Expected (Q6, Q7):**
  - The project starts with version 0 = the original scan (immutable reference).
  - Version 1 = the canonical mm working model.
  - History is linear after that.
- **Recommendation:**
  - `create_project_service` creates the version or versions in the same transaction (via an RPC or a DB function).
  - `create_initial_project_version_service` becomes idempotent (DB-07 unique root).
- **Dependencies:** GEO-04, DB-07, DB-13.
- **Regression risk:** Low.

### BL-07 — Project lifecycle and type aliasing
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:**
  - `status` is set to `in_progress` and never changes (`exported` and `manufactured` are unreachable).
  - `product_type`, `afo_type` and `helmet_type` are three names for one concept (`schemas/project.py`).
  - `ProjectCreate.current_step` and `workflow_state` are accepted but ignored by the service.
- **Expected (Q9, Q12):** Export (STL of the corrected positive) sets `exported`. The AFO aliases are dropped.
- **Recommendation:** Add explicit status transitions in the domain service, and remove the aliases after the frontend migration.
- **Regression risk:** Low.

## 9. Trim line editing

### BL-03 — Trim-line, smoothing and history UIs are not mounted
**Severity:** High · **Status:** CONFIRMED-CODE
- **Evidence:**
  - A repository-wide search finds no route that imports `TrimLinesPanel`, `SmoothingTool` or `MeasurementHistory`; only their own duplicates and barrels refer to them.
  - The viewer route renders only `HelmetScreen` (`app/projects/[projectId]/viewer/page.tsx:44`).
  - These components send requests without `Authorization` (FE-03).
- **Actual:** Workflows 9–12 are unreachable. Even if they were mounted:
  - the curves are corrupted (GEO-02);
  - the anchors are in the wrong frame (GEO-01);
  - trim lines duplicate on every save (DB-07);
  - the legacy line types `proximal/ankle/distal` are still used (`TrimLinesPanel` `LINE_ORDER`; see fix_report).
- **Expected (Q9):** Trim lines (ear cutouts, forehead, lower edge) belong to step 5 (shell), which starts after steps 1–4 are stable.
- **Recommendation:** Keep the components in `features/trim-lines`. Mount them in step 5 once GEO-01/02 are fixed, using the helmet line types only (Q12).
- **Dependencies:** GEO-01, GEO-02, FE-01, DB-08.
- **Regression risk:** Low.

## 10. Local geometry correction
- **Trace:** HelmetScreen step 4 is a static stub card. `SmoothingTool` is unmounted. `POST /geometry/apply-smoothing` runs Laplacian smoothing on the original scan and saves a version whose parent is the given ID.
- **Gaps vs Q8:** No signed offset, no preview, no limits, no self-intersection check (GEO-08). Edits don't chain (GEO-04).

### BL-02 — Analysis → Correction transition can never pass
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `services/workflow.py:164-171`; `lib/api.ts:452-467` (`setFlag` defined); no UI call site
- **Evidence:**
  - Moving to step 4 requires `workflow_state.asymmetry_calculated == true`, which only `POST …/workflow/set-flag` sets.
  - The UI never calls it; `AsymmetryOverlay` fetches the map but doesn't set the flag.
  - Steps 4–6 are stubs (`HelmetScreen.tsx:60-74,698-804`).
- **Actual:** Clicking «К коррекции (Шаг 4) →» always shows the blocked banner.
- **Expected:** The server sets the flag as a side effect of a successful asymmetry computation (BL-01). The UI never asserts flags itself.
- **Recommendation:** Move flag setting into the asymmetry service, and remove client access to `set-flag` (or restrict it to internal use).
- **Dependencies:** BL-01.
- **Regression risk:** Low.

### BL-01 — Workflow guards are advisory and bypassable
**Severity:** Critical · **Status:** CONFIRMED-CODE
- **Location:** `api/projects.py:63-67` (unauthenticated PATCH); `services/project.py:152-190`; `api/workflow.py:100-214`; `services/workflow.py`
- **Evidence:**
  - `PATCH /projects/{id}` accepts any `current_step` (1–6) and any `workflow_state` object, with no auth and no guard.
  - `set-flag` lets any authenticated user set any flag to true.
  - The `check-step` docstring says «переход выполнен на бэкенде» (the transition is performed on the backend), but the function only checks. The UI then persists the step with a separate PATCH (`HelmetScreen.tsx:286-288`).
  - `reset` with `from_step=2` also clears `landmarks_confirmed` even though the landmarks still exist.
  - All flag updates are read-modify-write on JSONB (BL-08).
- **Expected:** «Проверки выполняет бэкенд; фронтенд только показывает» (checks run on the backend; the frontend only displays), per `services/workflow.py:14-17`. The state must therefore be server-owned.
- **Impact:**
  - Steps can be skipped by direct API calls.
  - Flags may claim work that never happened (an asymmetry flag without an asymmetry computation).
  - Exports could be produced from unanalysed data once steps 5–6 exist.
- **Recommendation:**
  - Replace step and flag mutation endpoints with a single `POST /projects/{id}/transition {target_step}` that validates and persists atomically, using a `SELECT … FOR UPDATE` or an RPC.
  - Derive flags from facts: landmarks exist for the current version, an asymmetry result is stored for the current version, and so on.
  - Remove `current_step` and `workflow_state` from `ProjectUpdate`.
- **Dependencies:** SEC-01, DB-13.
- **Regression risk:** Medium (UI and tests change).

## 11–12. Project versioning; saving and retrieving versions
- **Trace:**
  - `save_mesh_as_new_version` uploads the STL to `processed/{project_id}/{uuid}.stl`, then inserts a row (`author_type`, `parent_version_id`).
  - Listing uses `GET /projects/{id}/versions`, and the UI picks the latest by `created_at`.
- **Defects:**
  - No initial version (BL-04).
  - Content is not derived from the parent (GEO-04).
  - The `'algorithm'` author type fails (DB-03).
  - The upload is not atomic with the insert (BL-08).
  - No author ID, hash or notes are recorded.
  - Landmarks, zones and trim lines are not snapshotted (DB-13).
  - No retrieval of a version mesh for display.
- **Expected (Q7):**
  - Linear history.
  - Rollback means a new version on top of the selected one.
  - Nothing is ever deleted.
  - Each version holds a snapshot of landmarks, zones and trim lines.
  - The original scan is immutable.

### BL-08 — Lost updates and partial writes
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:**
  - `set_workflow_flag` and `reset_downstream_flags` read `workflow_state`, modify it in Python and write it back (`services/workflow.py:231-255,268-298`).
  - `save_default_zones_for_project` deletes and then inserts (`services/zones.py:461-477`).
  - `save_mesh_as_new_version` uploads first and inserts afterwards (`services/versioning.py:87-116`).
  - The upload page chains three requests with no compensation.
- **Impact:** Two tabs or two users can overwrite each other's state; a crash leaves partial data.
- **Recommendation:**
  - Use Postgres functions (RPC) with transactions for multi-row changes.
  - JSONB updates via `jsonb_set` in SQL, or derived flags (BL-01).
  - Idempotency keys for the upload chain.
- **Regression risk:** Low.

## Missing requirements (product gaps surfaced by tracing)
1. The rules for the scan validation result model (Q5): hole-size threshold, auto-repair report.
2. A specification of the correction operation and its UI (Q8); limits pending clinical sign-off.
3. Shell and export specifications (Q9) — not started, by decision.
4. The clinic onboarding and invite flow (Q1).
5. Erase and anonymise procedures, and the retention period (Q10) **[ЮРИСТ]**.
6. A clinic contact for [КЛИНИКА] sign-off (Q13: none yet); the OFC pilot is blocked until one exists.
