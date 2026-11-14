# Project Inventory — JUDE Cranial Helmet Platform

> Audit date: 2026-11-06 · Branch: `main` @ `5fd41c4` · Mode: read-only audit
> Related: [CURRENT_SYSTEM_ARCHITECTURE](CURRENT_SYSTEM_ARCHITECTURE.md) · [BUGS_AND_RISKS](BUGS_AND_RISKS.md)

All statements below were verified against source code, not against existing documentation.

## 1. Repository at a glance

| Item | Value (verified) |
|---|---|
| Tracked files | 201 |
| Commits on `main` | 54 |
| Branches | `main`, `cleanup/structure`, `fix/broken`, `fix/bugs`, `refactor/cleanup` — **all merged into `main`** |
| Backend | FastAPI, Python 3.12.10 (`backend/.python-version`, `runtime.txt`) |
| Frontend | **Next.js 16.2.10**, React 19.2.4, three 0.185.1, @supabase/supabase-js ^2.110.7 (`frontend/package.json`) |
| Frontend test runner | `node:test` executed through `npx -y tsx --test` (no Jest) |
| Backend deps | `backend/requirements.txt` — 15 packages, **none pinned** |
| DB | Supabase Postgres; 10 migrations in `supabase/migrations/` + 1 stray SQL in `backend/scripts/` |
| CI | `.github/workflows/backend.yml`, `.github/workflows/frontend.yml` |
| Deployment artefacts | none (no Dockerfile / Procfile / vercel.json / render.yaml) |
| Binary assets in git | `design components/Michroma (1).zip`, `design components/Roboto_Mono.zip`, `backend/tests/fixtures/head_icosphere_sample.stl` |

Executed during audit (read-only, caches disabled): `pytest tests/ -q` → **116 passed, 5 warnings**; `ruff check .` → clean; `ruff format --check .` → 75 files formatted.

## 2. Backend modules (`backend/app`, 5 145 LOC incl. schemas)

| Module | LOC | Purpose | Status | Tests |
|---|---|---|---|---|
| `main.py` | 48 | App, CORS, router registration, `/health` | active | indirect |
| `core/config.py` | 24 | env loading via `os.getenv` (**not** pydantic-settings) | active | — |
| `core/database.py` | 24 | singleton Supabase client with **service-role key** | active | — |
| `core/auth.py` | 84 | `get_current_user` (Supabase `auth.get_user`), `require_role` | active; `require_role` **unused** | test_rls.py (unit) |
| `core/exceptions.py` | 29 | `JudeError`, `NotFoundError`, `ValidationError`, `ProcessingError` — no handlers | barely used (zones only) | — |
| `core/clinical_defaults.py` | 140 | clinical/engineering constants | active; `HELMET_AGE_*`, `CI_REFERENCE_*`, `CVAI_THRESHOLD_*` not used by logic | partial |
| `api/patients.py` | 47 | patients CRUD (create/list/get) | active | test_infant_patients |
| `api/projects.py` | 109 | projects, versions, zones | active | test_projects, test_infant_patients |
| `api/scans.py` | 180 | scan registration + background validation | active | **none** |
| `api/landmarks.py` | 115 | landmarks upsert/get | active | **none** |
| `api/head_measurements.py` | 178 | measurement save / list | active | test_head_measurements |
| `api/geometry.py` | 550 | geodesic, smoothing, asymmetry, head metrics, units | active | only `/head-metrics` endpoint tested |
| `api/trim_lines.py` | 92 | trim lines save / list | active | **none** |
| `api/workflow.py` | 214 | step guards and flags | active | service-level only |
| `services/head_frame.py` | 156 | head coordinate frame; PCA estimate | active; PCA **unused by API** | test_head_frame |
| `services/head_metrics.py` | 438 | slice, CI, diagonals, CVAI | active | test_head_metrics |
| `services/asymmetry.py` | 154 | mirror-distance map | active | test_asymmetry |
| `services/geodesic_curve.py` | 39 | multi-point geodesic path | active, **defective** (GEO-02) | test_geodesic_curve |
| `services/local_smoothing.py` | 270 | geodesic-weighted Laplacian | active | test_local_smoothing |
| `services/units.py` | 246 | unit detection/conversion | active; `detect_and_convert`, `convert_landmarks_to_mm` unused by API | test_units |
| `services/zones.py` | 477 | parametric zones, masks, persistence | active (no UI) | test_zones |
| `services/versioning.py` | 121 | save mesh as new version | active (header still says "ЗАГЛУШКА") | **none** |
| `services/workflow.py` | 298 | step guards | active | test_workflow |
| `services/patient.py` / `project.py` | 115 / 279 | service layer for patients/projects | active | yes |
| `services/mesh_loader.py` | 107 | load / download mesh | active | indirect |
| `services/geometry/{validator,preview,messages}.py` | 84/38/10 | scan validation & preview | active; preview **always fails > 50k faces** (GEO-06) | **none** |
| `schemas/*.py` | 7 files | Pydantic models | active | indirect |
| `routers/*.py` (7) | shims | `from app.api.X import *` (no `workflow`) | **obsolete** | — |
| `geometry/*.py` (4) | shims | re-exports of `services.geometry` / `mesh_loader` | **obsolete** | — |
| `dependencies/auth.py`, `services/database.py` | shims | re-exports | **obsolete** (tests import `app.dependencies.auth`) | — |

Scripts (`backend/scripts/`): `seed_test_scan.py` (service-key seed), `fetch_ids.py` (prints IDs), `test_geodesic_prototype.py` (prototype), `migrate_head_landmarks.sql` (**stray migration with `using (true)` policies**, see SEC-11).

## 3. HTTP API surface (26 routes + `/health`)

| Method | Path | Auth dep | Frontend caller | Contract matches? |
|---|---|---|---|---|
| POST | `/patients` | **no** | `CreatePatientForm` via `lib/patients.ts` → `api.patients.create` | yes (no `clinic_id` sent) |
| GET | `/patients` | yes | `api.patients.list`, dashboard (direct fetch) | yes |
| GET | `/patients/{id}` | **no** | `api.patients.get` | yes |
| GET | `/patients/{id}/measurements` | yes | `HeadDynamicsChart.jsx`, `MeasurementHistory` (unmounted) | yes |
| POST | `/scans` | yes | `upload/page.tsx` (direct fetch); `api.scans.create` (**missing `file_format`**) | page yes / api.ts no |
| GET | `/scans/{id}` | **no** | `api.scans.get` | partial (no preview fields in TS type) |
| PUT | `/scans/{id}/landmarks` | yes | `HeadLandmarksTool` (direct fetch) | yes; `api.scans.saveLandmarks` no |
| GET | `/scans/{id}/landmarks` | **no** | `api.scans.getLandmarks`, `HeadLandmarksTool` | yes |
| POST | `/scans/{id}/measurements` | yes | `HeadMetricsPanel.jsx` (direct fetch) | yes |
| GET/POST/PATCH | `/projects`, `/projects/{id}` | list: yes; create/get/patch: **no** | `api.projects.*`, upload page | yes |
| GET/POST | `/projects/{id}/versions` | **no** | GET via `api.projects.versions`; **POST never called** | — |
| GET/POST | `/projects/{id}/zones`, `/zones/default` | yes | `api.projects.getZones/initDefaultZones` — **never called from UI** | yes |
| POST | `/projects/{id}/workflow/check-step` | yes | `api.workflow.checkStep` | yes |
| POST | `/projects/{id}/workflow/set-flag`, `/reset` | yes | `api.workflow.setFlag/reset` — **never called from UI** | yes |
| POST | `/geometry/geodesic-curve` | **no** | `TrimLineDrawer` (unmounted); `api.geometry.computeGeodesicCurve` (**wrong field**) | drawer yes / api.ts no |
| POST | `/geometry/apply-smoothing` | **no** | `SmoothingTool` (unmounted); `api.geometry.applySmoothing` (**wrong path `/smooth-local`**) | tool yes / api.ts no |
| POST | `/geometry/asymmetry-map` | **no** | `AsymmetryOverlay` (direct fetch); `api.geometry.computeAsymmetry` (**wrong path `/asymmetry`**) | overlay yes / api.ts no |
| POST | `/geometry/head-metrics` | **no** | `HeadMetricsPanel.jsx` (direct fetch), `api.geometry.computeHeadMetrics` | yes |
| POST | `/geometry/detect-units`, `/convert-units` | **no** | `api.geometry.*` — **never called from UI** | yes |
| POST | `/trim-lines` | **no** | `TrimLinesPanel` (unmounted); `api.trimLines.save` (**wrong fields**) | panel yes / api.ts no |
| GET | `/trim-lines/{version_id}` | **no** | `TrimLinesPanel` (unmounted) | yes |
| GET | `/health` | no (intended) | — | — |

## 4. Frontend modules (`frontend/`, ≈11.8k LOC)

| Area | Files | Status |
|---|---|---|
| Routes (`app/`) | `login`, `dashboard`, `patients`, `patients/[id]`, `upload`, `projects/[projectId]/viewer`, root redirect | active; viewer renders `HelmetScreen` only |
| `features/helmet/` | `HelmetScreen` (809), `HeadLandmarksTool` (465), `AsymmetryOverlay` (467), `HeadMetricsPanel` (TS wrapper), `HeadSectionView` (wrapper) | active |
| `features/patients/` | `CreatePatientForm`, `PatientPicker` | active |
| `features/viewer/` | `ModelViewer`, `SmoothingTool`, `SavedLinesOverlay`, `LineHintOverlay` + 2 re-export shims | `ModelViewer` active (imported via `components/`); others **unmounted** |
| `features/trim-lines/` | `TrimLinesPanel`, `TrimLineDrawer`, `TrimLineControls` | **unmounted** |
| `features/metrics/` | `MeasurementHistory`, `HeadDynamicsChart`, `HeadSectionView` + shim | `MeasurementHistory` **unmounted** |
| `components/` | 10 files **byte-identical** to `features/` copies; 5 re-export shims; `AppLayout`; `ui/*` (9 primitives) | duplicates (FE-01) |
| `src/components/*.jsx` | `HeadMetricsPanel` (690), `HeadDynamicsChart` (834), `HeadSectionView` (452) | **actual implementations**, untyped JS |
| `lib/` | `api.ts` (623), `supabase.ts`, `patients.ts`, `three-utils.ts`, `fonts.ts`, `cn.ts` | `api.ts` partially drifted (FE-02) |
| `tests/` | 4 files, SSR-render + pure-function tests | see TESTING_AUDIT |

Byte-identical pairs (verified with `cmp`): `HeadSectionView` (×3 incl. `features/helmet`), `HeadDynamicsChart`, `SavedLinesOverlay`, `LineHintOverlay`, `SmoothingTool`, `TrimLinesPanel`, `ModelViewer`, `MeasurementHistory`, `TrimLineDrawer`. Diverged pair: `TrimLineControls` (200-line diff).

## 5. Database objects (from migrations)

| Table | Created in | RLS enabled | Policies (S/I/U/D) | Notes |
|---|---|---|---|---|
| `clinics` | initial_schem | yes | S | no insert path |
| `user_profiles` | initial_schem | yes | S, U (self) | role CHECK `technician`/`admin`; no provisioning |
| `patients` | initial_schem (+ birth_date, notes) | yes | S, I, U | `clinic_id` nullable; `anonymized_identifier` globally unique |
| `scans` | initial_schem | yes | S, I | `preview_*` columns **missing**; `scan_source` CHECK mismatched |
| `projects` | initial_schem (+ product_type, current_step, workflow_state) | yes | S, I, U | `afo_type` legacy default |
| `project_versions` | initial_schem | yes | S, I | `author_type` CHECK `human`/`ai` |
| `trim_lines` | initial_schem (+ created_at ×2, types) | yes | S, I | legacy + helmet line types |
| `head_measurements` | 20261018120000 | yes | S, I | indexes present |
| `head_landmarks` | 20261026000100 (`create if not exists`) | yes | S, ALL | **no `source` column** in migration version |
| `head_zones` | 20261027100000 | yes | S, I, U, D | only fully-covered table |
| storage `scan-files` | 20260720124500 | — | S, I for any authenticated | not clinic-scoped |

## 6. Documentation set (preserved, not modified)

`README.md`, `AGENTS.md`, `frontend/AGENTS.md`, `frontend/CLAUDE.md`, `docs/architecture.md`, `docs/blockers.md`, `docs/fix_report.md`, `docs/cleanup_report.md`. Accuracy assessment: [DOCUMENTATION_AUDIT](DOCUMENTATION_AUDIT.md).
