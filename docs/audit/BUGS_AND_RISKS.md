# Bugs and Risks — Master Index and Executive Summary

> Audit date: 2026-11-06 · Branch `main` @ `5fd41c4` · **Read-only audit; no source, test, schema or config was changed.**
> This file is the entry point. Full per-finding detail (evidence, expected, impact, recommendation, dependencies, regression risk) lives in the linked domain documents.

**Documents:**
[PROJECT_INVENTORY](PROJECT_INVENTORY.md) · [CURRENT_SYSTEM_ARCHITECTURE](CURRENT_SYSTEM_ARCHITECTURE.md) · [BACKEND_AUDIT](BACKEND_AUDIT.md) · [FRONTEND_AUDIT](FRONTEND_AUDIT.md) · [GEOMETRY_ENGINE_AUDIT](GEOMETRY_ENGINE_AUDIT.md) · [CLINICAL_LOGIC_AUDIT](CLINICAL_LOGIC_AUDIT.md) · [DATABASE_AND_SECURITY_AUDIT](DATABASE_AND_SECURITY_AUDIT.md) · [BUSINESS_LOGIC_AUDIT](BUSINESS_LOGIC_AUDIT.md) · [TESTING_AUDIT](TESTING_AUDIT.md) · [TECHNICAL_DEBT](TECHNICAL_DEBT.md) · [DOCUMENTATION_AUDIT](DOCUMENTATION_AUDIT.md)

**Status legend:**
- **EXEC**: reproduced by running code.
- **CODE**: certain from reading the source.
- **SCHEMA**: code contradicts migrations; verify on the live DB.
- **ASSUMPTION**: needs environment verification.
- **GAP**: code differs from a product-owner decision.

---

## Product-owner decisions

Received 2026-11-06. These are recorded as the "Expected" behaviour in the findings. **[КЛИНИКА]** means pending sign-off by the clinic's lead specialist; **[ЮРИСТ]** means pending legal review.

| Q | Decision | Affected findings |
|---|---|---|
| Q1 Tenancy | **Clinic = tenant.** `clinic_id` on every patient-data table, RLS on every table. MVP roles: `technician` (read, create, edit and export within own clinic) and `clinic_admin` (staff, protocol settings). The platform admin has no default access to patient data. No multi-clinic users in MVP. | SEC-01, SEC-02, SEC-05, DB-10, DB-11 |
| Q2 Thresholds | **No set is authoritative.** By default, no "норма / лёгкая / умеренная / тяжёлая" classification: numbers only, marked «не клинический вывод». Thresholds come from clinic protocol settings (`clinics.settings`), approved by the lead specialist. Literature sets may be stored as reference presets with their source, disabled by default. [КЛИНИКА] | CLIN-01, DB-12, DOC-01 |
| Q3 CVAI & diagonals | All four parameters are configurable and stored in each measurement's `params` with `algorithm_version`. Denominator: **larger diagonal by default (CHOA)**, `min(A,B)` as an option [КЛИНИКА]. Angle: 30° default, 40° option [КЛИНИКА]. Centre: contour centroid of the section. Slice: max perimeter in 20–60 mm (default). Final protocol to be fixed after the clinic responds. | CLIN-02, CLIN-03 |
| Q4 Circumference | Target: match tape OFC. Reference plane: max-perimeter plane parallel to the head-frame horizontal (as in Q3). Pilot comparison against the clinic's manual measurements; the clinic sets the tolerance. [КЛИНИКА] | CLIN-04, DOC-05 |
| Q5 Scans | Open-neck scans are allowed (the normal case). Small holes are auto-filled and the changes shown. The neck opening is expected. Watertight is required only for exported files (shell or positive). | GEO-07 (escalated), BL-05 |
| Q6 Units | Auto-detect by extents, plus one-click user confirmation (mandatory when ambiguous). The original file is immutable. The mm mesh becomes the canonical working model (first derived version). | GEO-04, GEO-05 |
| Q7 Versioning | Linear history in MVP (no branching UI); keep `parent_version_id`. Rollback means the next edit creates a new version on top; old versions are never deleted. Each version holds a snapshot of landmarks, zones and trim lines. The original scan is always immutable. | GEO-04, DB-13, BL-04 |
| Q8 Correction | Operations act on the head positive. `+` = outward along the normal (more room in the helmet), `−` = inward. Direction: normal or towards a target. Geodesic falloff. Preview first; applying creates a version. Default limits: ≤ 10 mm add, ≤ 5 mm remove per operation, stored in `clinical_defaults.py` [КЛИНИКА]. Self-intersection validator after each operation. | GEO-08 (escalated), CLIN-05 |
| Q9 Steps 5–6 | Start only after steps 1–4 are stable. Export P0: STL of the corrected positive. Shell STL: P0 or P1 depending on the clinic's manufacturing method (printing or forming on the positive) [КЛИНИКА]. 3MF and OBJ: P1. Manufacturer handoff is a file download, with no integrations. | BL-03, BL-07 |
| Q10 Data, audit, regulatory | Synthetic data only until a clinic contract. Pseudonyms instead of names; the clinic keeps the mapping. Audit log of patient-data reads and exports (who, what, when). On-request deletion: physical file deletion plus row anonymisation. Retention period and SaMD class undetermined [ЮРИСТ]. Don't use «диагностика» or «лечение». | SEC-12, SEC-13, DB-09, DOC-06 |
| Q11 Deployment | Frontend on Vercel. Staging and production are separate Supabase projects. | SEC-09, CI-02 |
| Q11a Backend host | **Railway** (confirmed 2026-11-06). Two Railway environments (staging, production), each paired with its own Supabase project. | CI-02, SEC-09 |
| Q12 AFO legacy | **Confirmed: drop all AFO legacy** — `afo_type`, `helmet_type` alias, `posterior_leaf_spring`, line types `proximal/ankle/distal`, `cast_negative`. | DB-08, BL-07, TD-16 |
| Q12a Line-type mapping | Delegated to the audit (PO: "decide you"). **Decision:** `proximal→forehead`, `ankle→ear_cutout`, `distal→lower_edge`, the aliases already documented in `schemas/trim_line.py:8-11` and `api/trim_lines.py:30`. Every migrated row gets `geometry_data.needs_regeneration = true`, because stored curves are corrupted (GEO-02) and may be in the viewer frame (GEO-01). | DB-08 |
| Q13 Clinic contact | **None yet.** Every [КЛИНИКА] item keeps its engineering default and is labelled "не утверждено клиникой". No severity classification is shown (Q2 default). CVAI denominator (Q3) and correction limits (Q8) ship as configurable defaults marked unapproved. **The OFC pilot (Q4) is blocked** until a contact exists. | CLIN-01, CLIN-03, CLIN-04, GEO-08 |

**Approved changes to the refactoring plan:**
- P3: convert JSX to TypeScript **incrementally, when a file is touched**, not as a separate task.
- P4: Playwright e2e for **3 scenarios only**: S1 primary intake, S2 design, S3 follow-up visit.

**Still open:**
1. A clinic contact for [КЛИНИКА] sign-off. Until one exists, clinical defaults stay unapproved and the OFC pilot is blocked (Q13).
2. Retention period and medical-device class [ЮРИСТ] (Q10).

---

## 1. Overall project health

🔴 **Prototype-grade; not safe for real patient data.**

- **Strengths:**
  - Clear, well-documented clinical math: an orthonormal head frame, robust slicing, CI/CVAI.
  - A good parametric, resolution-invariant zone design.
  - A deterministic, lint-clean codebase; 116 backend tests pass.
  - A tidy UI shell with disclaimers.
- **Blockers:**
  - No effective authentication on 17 routes, and no tenant isolation: the service-role key is used for all traffic and Storage is open to every authenticated user.
  - The viewer and backend use **different coordinate frames**, so landmark-based results are wrong for typical scans.
  - Multi-point **trim curves are corrupted**.
  - Schema/code mismatches break validation, two of the three scan sources, unit conversion and landmarks on a clean DB.
  - About half of the advertised workflow (trim lines, correction, versioning, history) is unreachable from the UI.

## 2. Critical issues

| ID | Title | Status | Detail |
|---|---|---|---|
| SEC-01 | 17 API routes without authentication | CODE | [DB&Sec](DATABASE_AND_SECURITY_AUDIT.md#sec-01--unauthenticated-endpoints-expose-and-mutate-patient-data) |
| SEC-02 | Service-role client for all traffic → RLS bypassed, no tenant filter | CODE | [DB&Sec](DATABASE_AND_SECURITY_AUDIT.md#sec-02--service-role-client-used-for-all-user-traffic-no-tenant-filtering) |
| SEC-03 | Storage bucket readable/writable by any authenticated user | SCHEMA | [DB&Sec](DATABASE_AND_SECURITY_AUDIT.md#sec-03--storage-bucket-readable-and-writable-by-any-authenticated-user) |
| DB-01 | `scans.preview_*` columns missing → scans stuck `pending` | SCHEMA | [DB&Sec](DATABASE_AND_SECURITY_AUDIT.md#db-01--scanspreview_mesh_url--preview_face_count-missing-from-migrations) |
| GEO-01 | Viewer (centred) vs backend (file) coordinate frames | CODE | [Geometry](GEOMETRY_ENGINE_AUDIT.md#geo-01--viewer-and-backend-use-different-coordinate-frames) |
| GEO-02 | Geodesic stitching reversed — 141 mm jumps | EXEC | [Geometry](GEOMETRY_ENGINE_AUDIT.md#geo-02--multi-point-geodesic-curves-are-stitched-in-reverse) |
| BL-01 | Workflow guards bypassable; flags client-asserted | CODE | [Business](BUSINESS_LOGIC_AUDIT.md#bl-01--workflow-guards-are-advisory-and-bypassable) |

## 3. Ranked index of all findings

### High
| ID | Title | Status | Doc |
|---|---|---|---|
| SEC-04 | SSRF via client `file_url` | CODE | DB&Sec |
| SEC-05 | Tenancy & roles not provisioned; `clinic_id` NULL | CODE+SCHEMA | DB&Sec |
| SEC-12 | No audit log (GAP vs Q10) | GAP | DB&Sec |
| DB-02 | `scan_source` CHECK rejects UI values | SCHEMA | DB&Sec |
| DB-03 | `author_type` CHECK rejects `'algorithm'` → convert-units always 502 | SCHEMA | DB&Sec |
| DB-04 | Conflicting `head_landmarks` definitions; migrations not reproducible | SCHEMA | DB&Sec |
| GEO-03 | Asymmetry heatmap never renders for STL (vertex parity) | CODE | Geometry |
| GEO-04 | Versions never used as geometry input | CODE | Geometry |
| GEO-05 | Units pipeline unreachable / inconsistent | CODE | Geometry |
| GEO-06 | Preview always fails > 50k faces (missing dep) | EXEC | Geometry |
| GEO-07 | Watertight required (GAP vs Q5); inside-out undetected | CODE | Geometry |
| GEO-08 | Correction ≠ specified signed-offset operation (GAP vs Q8) | CODE | Geometry |
| CLIN-01 | Thresholds: 4 inconsistent sources; UI classifies by default (GAP vs Q2) | CODE | Clinical |
| CLIN-02 | Measurement history client-asserted, not reproducible | CODE | Clinical |
| BL-02 | Step 3→4 always blocked (flag never set) | CODE | Business |
| BL-03 | Trim-line / smoothing / history UIs not mounted | CODE | Business |
| BL-04 | Initial project version never created | CODE | Business |
| BL-05 | Upload flow non-transactional; ignores validation | CODE | Business |
| BE-01 | AGENTS.md rules vs code (Settings, AppError) | CODE | Backend |
| BE-02 | Unpinned deps; missing `fast_simplification` | CODE/EXEC | Backend |
| FE-01 | 10 duplicate components; untyped JSX core | CODE | Frontend |
| FE-02 | `lib/api.ts` contract drift | CODE | Frontend |
| TEST-01 | Green suite hides critical defects | EXEC | Testing |
| TEST-02 | "RLS tests" don't test RLS | CODE | Testing |
| TEST-03 | Geodesic tests can't fail on ordering | EXEC | Testing |
| DOC-02 | AGENTS.md prescribes non-existent APIs | CODE | Docs |
| DOC-05 | Missing specifications | — | Docs |

### Medium
SEC-06, SEC-07, SEC-08, SEC-09, SEC-10, SEC-13 · DB-05, DB-06, DB-07, DB-09, DB-10, DB-11, DB-12, DB-13 · GEO-09, GEO-10, GEO-11 · CLIN-03, CLIN-04, CLIN-05, CLIN-06, CLIN-07 · BL-06, BL-07, BL-08 · BE-03, BE-04, BE-05 · FE-03, FE-04 · CI-01, CI-02 · TEST-04, TEST-05, TEST-06 · DOC-01, DOC-06

### Low
SEC-11 (High if the script was applied) · DB-08 · GEO-12, GEO-13 · CLIN-08 · BE-06 · TEST-07 · DOC-03, DOC-04

## 4. CI / deployment findings (detail)

### CI-01 — CI pipeline gaps
**Severity:** Medium · **Status:** CODE
- **Location:** `.github/workflows/backend.yml`, `.github/workflows/frontend.yml`, `frontend/package.json:10`
- **Evidence:**
  - Unpinned `pip install -r requirements.txt` with no cache.
  - `test_rls.py` is excluded although it needs no DB.
  - No coverage report.
  - No migration apply or lint step.
  - No `pip-audit`, `npm audit` or secret scanning.
  - Both workflows run on every push to every branch.
  - `npm test` uses `npx -y tsx`, which can download packages at test time, although `tsx` is already a devDependency.
  - CI sets the unused env vars `SUPABASE_KEY` and `SECRET_KEY`.
- **Impact:** Non-reproducible builds; schema drift (DB-01..04) and vulnerable dependencies go undetected.
- **Recommendation:**
  - Use locked deps with a pip cache.
  - Add a `supabase start` job that applies the migrations and runs the integration tests.
  - Add audit and secret-scan steps.
  - Use `tsx` from `node_modules`.
  - Add coverage reporting.
- **Dependencies:** BE-02, TEST-02, TEST-05.
- **Regression risk:** None.

### CI-02 — No deployment artefacts; environment not parametrised
**Severity:** Medium · **Status:** CODE
- **Evidence:**
  - There's no Dockerfile, Procfile or platform config; README mentions "Railway / Render" only.
  - CORS origins are hardcoded (`main.py:20-33`).
  - `/health` doesn't check the DB or Storage.
  - Font zip archives are committed under `design components/` (with a space in the folder name).
  - No staging/production separation in config, although PO Q11 requires two Supabase projects.
- **Recommendation (host decided: Railway):**
  - Add a backend `Dockerfile` (Python 3.12-slim with the geometry deps). Prefer it over Nixpacks so the geometry stack is pinned exactly, and add a `railway.json` with the start command and healthcheck path.
  - Use two Railway environments (staging, production), each with its own Supabase project credentials, and later a separate worker service for the job queue (BE-05).
  - Use `Settings` per environment.
  - Add a readiness endpoint.
  - Set up Vercel env groups for staging and production.
  - Move the font archives out of the repo root.
- **Dependencies:** BE-01, SEC-09; Q11a (Railway).

## 5. Assumptions to verify on the live database

| # | Check | Query / method | Related |
|---|---|---|---|
| A1 | Do `scans.preview_mesh_url`/`preview_face_count` exist? | `select column_name from information_schema.columns where table_name='scans'` | DB-01 |
| A2 | Actual `scans.scan_source` and `project_versions.author_type` constraints | `select conname, pg_get_constraintdef(oid) from pg_constraint where conrelid in ('scans'::regclass,'project_versions'::regclass)` | DB-02, DB-03 |
| A3 | `head_landmarks` shape; was the stray script applied? | `\d head_landmarks`; `select policyname from pg_policies where tablename='head_landmarks'` | DB-04, SEC-11 |
| A4 | Patients without clinic; users without profile | see SEC-05 queries | SEC-05 |
| A5 | Storage policies actually in force | `select * from pg_policies where schemaname='storage'` | SEC-03 |
| A6 | Any scans stuck in `pending` | `select count(*) from scans where validation_status='pending' and uploaded_at < now() - interval '1 hour'` | DB-01, BE-05 |
| A7 | Stored landmarks captured in viewer frame (offset ≈ bbox centre) | compare landmark centroid vs file bbox centre per scan | GEO-01 |
| A8 | Real data present despite Q10 "synthetic only" | review `patients` row count & identifiers | SEC-13 |

---

## 6. Architectural weaknesses
1. A service-role "god client" serves user traffic, so RLS is decorative (SEC-02).
2. Auth is opt-in per route (SEC-01).
3. The service layer covers only half the routers, and services depend on FastAPI (BE-01, BE-03).
4. Geometry operates on the raw scan, not on versions, and there is no explicit coordinate or units contract (GEO-01, GEO-04, GEO-05).
5. Clinical state is client-asserted: measurements and workflow flags (CLIN-02, BL-01).
6. Heavy work runs in the API process, with blocking async handlers (BE-05, GEO-09).
7. The frontend has duplicated components, an untyped core and a drifted API client (FE-01, FE-02).
8. Migrations are not the source of truth, because of drift (DB-04), and nothing checks them in CI (CI-01).

## 7. Business-logic inconsistencies
- The wizard can't pass step 3; steps can be bypassed through `PATCH` (BL-01, BL-02).
- Projects are created before validation, and invalid scans are shown as «В обработке» (BL-05).
- Versions are recorded but never used or created (GEO-04, BL-04).
- History stores client numbers without provenance (CLIN-02).
- Landmark edits don't invalidate downstream results (CLIN-06).
- Patient identifiers are unique across all clinics (BL-06).

## 8. Missing requirements
Partly answered by Q1–Q12; what remains:
- A clinic contact and sign-off procedure for [КЛИНИКА] items (none yet, Q13).
- Retention period and medical-device class [ЮРИСТ].
- Hole-size threshold for auto-fill (Q5).
- OFC tolerance (Q4).
- Shell/export specification (Q9, deferred).

---

## Target architecture

```mermaid
flowchart TB
  subgraph FE[Next.js (Vercel)]
    UI[features/* (typed)] --> C[Generated API client (OpenAPI)]
    V[Viewer: sends FILE-frame coords + units]
  end
  C -->|Bearer JWT| API
  subgraph API[FastAPI (stateless)]
    R[Routers: auth by default, response models, exception handlers]
    S[Domain services: Patient · Scan · ProjectVersion · Measurement · Workflow(state machine) · Protocol]
    R --> S
  end
  S -->|user-JWT client → RLS enforced| DB[(Supabase Postgres: clinic_id everywhere, versioned snapshots, audit_events)]
  S -->|enqueue| Q[(Job queue)]
  W[Worker (service role)] --> Q
  W --> GEO[jude_geometry package: pure, versioned; inputs mesh+frame+units; outputs + algorithm_version + mesh hash]
  W --> ST[(Storage: clinic/{id}/… policies; signed URLs)]
  S --> ST
```

**Principles:**
- **Tenancy:** clinic = tenant, enforced by RLS on every table and every Storage path (Q1).
- **Server-owned state:** workflow flags are derived from persisted facts; measurements are computed server-side with full provenance and the clinic protocol version (Q2, Q3).
- **Immutable original and linear versions:** each version carries a mesh hash and snapshots of landmarks, zones and trim lines (Q6, Q7).
- **One coordinate contract:** the file frame in mm. The viewer converts with `worldToLocal`, and units are normalised at version 1 (Q6).
- **Geometry as a library:** the same package is used by the API (light operations) and the worker (heavy operations), pinned and versioned.
- **Clinical settings as data:** `clinics.settings` holds thresholds, the CVAI denominator, the angle and correction limits; nothing clinical is hardcoded (Q2, Q8).
- **Observability:** structured logs with correlation IDs; append-only audit events for patient-data reads and exports (Q10).

## Refactoring sequence

Approved with the changes noted. Each item starts with a failing test (see [TESTING_AUDIT §4](TESTING_AUDIT.md#4-tests-to-write-before-each-planned-fix-fail-first)).

| Phase | Goal | Items |
|---|---|---|
| **P0 — stop the bleeding** | security & data integrity | SEC-01 (router-level auth + route-walker test), SEC-02 (user-scoped client; clinic filters), SEC-03 (path-scoped Storage), SEC-04 (key-only `file_url`), SEC-05 (clinic from profile), DB-01..04 (reconciling migration), SEC-11 (drop stray policies), DB-06 indexes |
| **P1 — correctness** | trustworthy numbers | GEO-01 (worldToLocal + off-centre test + landmark data check), GEO-02 (path reversal + tests), GEO-03 (vertex mapping), GEO-06 (`fast_simplification`), GEO-05 (units before scale validation, ambiguous flag), GEO-07 (open-neck acceptance, orientation check), GEO-09 (non-blocking handlers) |
| **P2 — integrity** | coherent workflow | GEO-04 + BL-04 (versions chain, initial versions), DB-13 (snapshots), CLIN-02/03 (server-computed measurements, denominator param, provenance), BL-01/02 (server-owned state machine), BL-05 (validation-gated, compensating upload), BE-05 (worker), SEC-12 (audit log) |
| **P3 — structure** | maintainability | BE-01/02/03/04/06, FE-01 (dedupe), **JSX→TS only when a file is touched**, FE-02/03 (generated client), CLIN-01/05 + DB-12 (clinic protocol settings, constants), DB-08/BL-07 (drop AFO legacy — Q12), DB-10/11 |
| **P4 — quality** | regression safety | TEST-02/05 (local Supabase integration), TEST-04 (API + auth matrix), TEST-06 (Vitest/RTL + contract), **Playwright e2e for S1, S2, S3 only**, TEST-07 golden corpus, CI-01 gates |
| **P5 — documentation** | accurate docs | rewrite README, architecture.md, AGENTS.md; add specs from DOC-05; wording glossary (DOC-06); historical reports untouched |

Then: GEO-08 (the correction operation per Q8) completes step 4. Steps 5–6 (Q9) start after steps 1–4 are stable.
