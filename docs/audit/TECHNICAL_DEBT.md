# Technical Debt Register

> Audit date: 2026-11-06 · Effort: S ≤ 1 day, M 2–4 days, L 1–2 weeks (single developer, including tests).
> Phases refer to the approved sequence P0–P5 ([BUGS_AND_RISKS § Refactoring sequence](BUGS_AND_RISKS.md#refactoring-sequence)).

| ID | Debt item | Location | Linked findings | Effort | Phase | Notes |
|---|---|---|---|---|---|---|
| TD-01 | Service-role client for all traffic; no request-scoped client | `core/database.py` | SEC-02 | L | P0 | requires policy completion (DB-05) |
| TD-02 | Auth opt-in per route | `app/api/*` | SEC-01 | S | P0 | router-level dependency |
| TD-03 | Schema drift between code and migrations | migrations, `scripts/migrate_head_landmarks.sql` | DB-01..04, SEC-11 | M | P0 | one reconciling migration + CI apply check |
| TD-04 | Unpinned Python deps; dev tools in runtime | `requirements.txt` | BE-02 | S | P3 (pin early if possible) | add `fast_simplification` in P1 |
| TD-05 | Viewer centring without inverse transform | `ModelViewer.tsx` | GEO-01 | S | P1 | data migration for stored landmarks |
| TD-06 | Geodesic stitching | `geodesic_curve.py` | GEO-02 | S | P1 | regenerate stored curves |
| TD-07 | Geometry reads original scan instead of version | `mesh_loader.py`, `api/geometry.py` | GEO-04 | M | P2 | |
| TD-08 | Client-asserted measurements & workflow flags | `head_measurements.py`, `workflow.py` | CLIN-02, BL-01 | M | P2 | |
| TD-09 | `Settings` / exception hierarchy absent | `core/config.py`, `core/exceptions.py` | BE-01 | M | P3 | then update AGENTS.md |
| TD-10 | Inline DB access in 5 routers | `api/scans.py`, `landmarks.py`, `trim_lines.py`, `head_measurements.py`, `geometry.py` | BE-03 | M | P3 | |
| TD-11 | Compatibility shims | `app/routers/*`, `app/geometry/*`, `app/dependencies/auth.py`, `app/services/database.py` | BE-04 | S | P3 | update test imports first |
| TD-12 | 10 byte-identical frontend components + diverged `TrimLineControls` | `components/` vs `features/` | FE-01 | S–M | P3 | choose canonical copy |
| TD-13 | Untyped JSX core (≈2 000 LOC) | `src/components/*.jsx` | FE-01 | — | P3 (incremental) | **approved: convert only when a file is touched** |
| TD-14 | Hand-written, drifted API client; ≈20 direct fetches | `lib/api.ts`, call sites | FE-02, FE-03 | M | P3 | generate from OpenAPI |
| TD-15 | Hardcoded clinical/engineering numbers | see CLIN-05 table | CLIN-05, CLIN-01 | S | P3 | clinic protocol settings for clinical values |
| TD-16 | AFO legacy (`afo_type`, legacy line types, `cast_negative`, alias logic, comments) | migrations, `schemas/project.py`, `TrimLinesPanel.tsx:35,62` | DB-08, BL-07 | M | P3 | **approved (Q12)**; data migration for line types |
| TD-17 | In-process background jobs, `print()` logging | `api/scans.py`, `preview.py` | BE-05 | M | P2–P3 | worker + structured logging |
| TD-18 | Blocking CPU in async handlers; geodesic re-init per segment | `api/geometry.py`, `geodesic_curve.py` | GEO-09 | S | P1–P3 | |
| TD-19 | Duplicated head-frame math and age calc in frontend | `HeadMetricsPanel.jsx:23`, `lib/patients.ts:24` | CLIN-07, CLIN-08 | S | P3 | backend returns frame + age |
| TD-20 | Pydantic v1 `class Config` (4 schemas); missing response models | `schemas/*` | BE-06 | S | P3 | |
| TD-21 | Stale module headers & misleading docstrings | `versioning.py`, `scans.py`, `asymmetry.py`, `head_measurements.py` | BE-04, GEO-13, SEC-02 | S | P3 | |
| TD-22 | Missing FK indexes; per-row `auth.uid()` in policies | migrations | DB-06 | S | P0–P3 | |
| TD-23 | Tests that lock in wrong behaviour | see TESTING_AUDIT §3 | TEST-02, TEST-05 | M | P4 | replace with integration tests |
| TD-24 | No deployment artefacts; env not parametrised | repo root | CI-02, SEC-09 | M | P3–P4 | backend on Railway (Dockerfile + railway.json, staging/prod) |
| TD-25 | Binary font zips in git (`design components/`) | repo root | CI-02 | S | P5 | move to `frontend/public/fonts` (already present) or LFS |
| TD-26 | Duplicate migrations (`trim_lines.created_at` ×2), filename typo `initial_schem` | `supabase/migrations` | DB-08 | — | — | **do not rename applied migrations**; document only |

## Debt themes
1. **The security model was not built in from the start**: TD-01, TD-02, TD-03 and TD-22. Fixing it requires both schema work and code changes.
2. **Integration seams are untested**: TD-05 through TD-08 and TD-23. This is why the critical defects coexist with a green CI run.
3. **Earlier structural cleanups are incomplete**: TD-11 through TD-14 and TD-16. cleanup_report.md claims the duplicates were removed; they still exist.
4. **Reproducibility debt**: TD-04, TD-07 and TD-08 block any clinical pilot (PO Q4).

## Items explicitly not considered debt
- The parametric zone model (no vertex indices) is a good design and should be kept.
- The Russian user-facing messages in the validation and geometry errors are fine; their structure needs an error code added (SEC-07).
