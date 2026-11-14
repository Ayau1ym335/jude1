# Frontend Audit

> Audit date: 2026-11-06 · Scope: `frontend/` (Next.js 16.2.10, React 19, three 0.185)
> Workflow-level consequences: [BUSINESS_LOGIC_AUDIT](BUSINESS_LOGIC_AUDIT.md) · Coordinate issue detail: [GEOMETRY_ENGINE_AUDIT § GEO-01](GEOMETRY_ENGINE_AUDIT.md#geo-01--viewer-and-backend-use-different-coordinate-frames)

## Summary

The UI shell (layout, design primitives, wizard) is tidy, but:

- About 30% of the feature code is **dead or duplicated**: 10 byte-identical component copies, and unmounted trim-line, smoothing and history tools.
- The real metrics UI lives in **untyped JSX**.
- The central API client `lib/api.ts` has **drifted from the backend contract**, so most real calls bypass it.
- The viewer's coordinate handling invalidates landmark-based analysis (GEO-01).

---

### FE-01 — Duplicated components and untyped JSX core
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `frontend/components/*.tsx` vs `frontend/features/*/*.tsx`; `frontend/src/components/*.jsx`
- **Evidence:**
  - `cmp` shows these files are byte-identical: `HeadSectionView` (`components/`, `features/helmet/`, `features/metrics/`), `HeadDynamicsChart`, `SavedLinesOverlay`, `LineHintOverlay`, `SmoothingTool`, `TrimLinesPanel`, `ModelViewer`, `MeasurementHistory`, `TrimLineDrawer`.
  - `TrimLineControls` differs by 200 diff lines between `components/` and `features/trim-lines/`.
  - The `features/` copies import from `@/components/...` (for example `features/trim-lines/TrimLinesPanel.tsx:24-31`), so the "feature" layer depends on the "shared" layer that duplicates it.
  - `HeadMetricsPanel` (690 LOC), `HeadDynamicsChart` (834) and `HeadSectionView` (452) are implemented in `src/components/*.jsx` and wrapped by 28–45-line TS files. `tsconfig.json` has `allowJs: true`, so these escape `strict` typing.
  - `docs/cleanup_report.md` (commit fea1ff6, "eliminate component duplicates") claims this was fixed.
- **Actual:** Edits land in one copy while the other is the one imported. Which `TrimLineControls` is canonical is undefined.
- **Expected (AGENTS.md):** Domain components live in `features/<domain>/`, shared UI in `components/`, strict types and no `any`.
- **Impact:** Divergence bugs, double review cost, and the core clinical display (CI/CVAI table, severity colours) has no type safety.
- **Recommendation:**
  1. Keep the `features/` copies, make `components/` contain `ui/` and `AppLayout` only, and fix imports.
  2. Pick a canonical `TrimLineControls` after a diff review.
  3. Per the approved P3 change, migrate JSX to TS **incrementally whenever a file is touched**.
- **Dependencies:** BL-03 (decide whether unmounted tools are kept).
- **Regression risk:** Medium. Import paths change, and the tests import the `components/` copies (`tests/HeadMetrics.test.tsx:11-12`).

### FE-02 — `lib/api.ts` contract drift
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `frontend/lib/api.ts`
- **Evidence (method → mismatch vs backend):**

| Method (line) | Frontend sends / expects | Backend actual |
|---|---|---|
| `geometry.computeAsymmetry` (507-517) | `POST /geometry/asymmetry`, `{max_distance_mm}`, returns `{distances}` | `POST /geometry/asymmetry-map`, `{threshold_mm}`, returns `{values,min,max,mean_abs,percent_over_threshold,threshold_mm,vertex_count}` |
| `geometry.applySmoothing` (519-535) | `POST /geometry/smooth-local`, `{center_vertex_index, radius_mm}`, returns `ScanRead` | `POST /geometry/apply-smoothing`, `{scan_id, version_id, center_point, radius, intensity, iterations}`, returns `{new_mesh_url, center_vertex_idx, vertices_moved}` |
| `geometry.computeGeodesicCurve` (537-547) | `{scan_id, landmark_points}` | `{scan_id, click_points}` |
| `trimLines.save` (581-595) | `{project_version_id, line_type, points}` | `{version_id, line_type, anchor_points, curve_points}` |
| `scans.create` (299-306) | `{patient_id, file_url}` | `file_format` **required** |
| `scans.saveLandmarks` (315-331) | all optional + `landmarks_data` | all three required; `landmarks_data` unknown; `source` |
| `workflow.checkStep` (435-447) | treats any 422 as a "blocked" response | FastAPI request-validation 422 has `detail: [...]`, so `detail["blocked_by_step"]` is undefined and validation errors are masked |
| types | `ScanRead` lacks `preview_*`, `scan_source`; `ProjectVersionRead` lacks `parent_version_id`, `author_type`; `LandmarkRead` lacks `id`, `source`, `created_at` | — |

  Also, `type ApiResponse = Record<string, any>` with `eslint-disable` (line 6-7) violates the "no `any`" rule.
- **Actual:** The broken methods are unused (the call sites use direct `fetch`), so the drift is latent, but anyone "following the rules" would ship broken calls.
- **Expected:** A single typed client that matches the OpenAPI schema.
- **Impact:** Developer traps, and no compile-time detection of backend changes.
- **Recommendation:** Generate the client from FastAPI's OpenAPI (for example `openapi-typescript` plus a thin fetch wrapper) after BE-06 adds response models, and delete the hand-written duplicates.
- **Dependencies:** BE-06, FE-03.
- **Regression risk:** Low (the affected methods are dead today).

### FE-03 — Direct `fetch` calls bypass `lib/api.ts`; some omit auth
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `app/dashboard/page.tsx:78-84`, `app/upload/page.tsx:184-215`, `features/helmet/AsymmetryOverlay.tsx:259-273`, `features/helmet/HeadLandmarksTool.tsx:147,168,315`, `src/components/HeadMetricsPanel.jsx:114,227,278`, `src/components/HeadDynamicsChart.jsx:485-490`, `features/metrics/MeasurementHistory.tsx:206-210`, `features/trim-lines/TrimLinesPanel.tsx:102,123`, `features/trim-lines/TrimLineDrawer.tsx:121-128`, `features/viewer/SmoothingTool.tsx:61,83-86` (and their `components/` duplicates)
- **Evidence:**
  - `process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000"` is repeated about 12 times.
  - `TrimLinesPanel`, `TrimLineDrawer` and `SmoothingTool` send **no `Authorization` header**. They only work because those backend routes are unauthenticated (SEC-01).
- **Impact:**
  - Once SEC-01 is fixed, these tools break.
  - Error handling is inconsistent.
  - In production builds the API URL silently falls back to localhost if the env var is missing.
- **Recommendation:**
  - Route all calls through the generated client from FE-02.
  - Fail the build when `NEXT_PUBLIC_API_URL` is missing.
  - Add an ESLint `no-restricted-globals` rule for `fetch` outside `lib/`.
- **Dependencies:** FE-02, SEC-01.
- **Regression risk:** Low.

### FE-04 — Viewer always loads the full-resolution original; dead fallbacks
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `features/helmet/HelmetScreen.tsx:191-231,286-296,563-565,798`, `features/viewer/ModelViewer.tsx:231-250,279-304`
- **Evidence:**
  - **Downloads:**
    - The viewer downloads `scan.file_url` (the original, up to 100 MB). It never uses `preview_mesh_url` or a version `mesh_url`.
    - The `getPublicUrl` fallback (`:210-216`) can't work for the private `scan-files` bucket.
  - **Error handling:**
    - Step-change errors are swallowed (`catch {}` at `:289-294`).
    - Export uses `alert()`.
    - Invalid scans are shown as "В обработке" (`:563-565`); see BL-05.
  - **Rendering and cleanup:**
    - OBJ: only the first child mesh is used for raycast and colours (`ModelViewer.tsx:241-243`).
    - On unmount, the main mesh's geometry and material are never disposed (only the renderer and the preview sphere are), which leaks memory when files change.
- **Impact:** Slow loads on clinic networks, misleading status, and silent failures.
- **Recommendation:**
  - Show the preview for navigation and the canonical working version (PO Q6/Q7) for analysis.
  - Surface errors.
  - Dispose geometries and materials.
- **Dependencies:** GEO-04, GEO-06, BL-05.
- **Regression risk:** Low.

### SEC-10 — Client-only route protection and stale tokens
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `components/AppLayout.tsx:23-31`, `app/upload/page.tsx:115-127`, `app/projects/[projectId]/viewer/page.tsx:19-30`, `app/patients/page.tsx:54`, `app/patients/[id]/page.tsx:59`, `app/dashboard/page.tsx:62`; there is no `middleware.ts`.
- **Evidence:**
  - Every page calls `supabase.auth.getSession()` once and stores `session.access_token` in state.
  - There is no `onAuthStateChange` subscription, so refreshed tokens are not propagated to components that captured the old one.
  - `lib/supabase.ts:3-4` falls back to `https://placeholder.supabase.co`.
- **Impact:**
  - After the access token expires (about 1 h by default), API calls from long-lived screens such as `HelmetScreen` fail with 401.
  - Protected page shells render briefly before the redirect.
  - A misconfigured deploy fails late.
- **Recommendation:**
  - Use `@supabase/ssr` with middleware for route protection.
  - Add a single `useSession()` hook subscribed to `onAuthStateChange`.
  - Make the API client read the current token on each call.
  - Fail fast when the Supabase env vars are missing.
- **Dependencies:** FE-02.
- **Regression risk:** Low.

### GEO-01 (frontend aspect) — Raycast points are not converted back to file coordinates
**Severity:** Critical · **Status:** CONFIRMED-CODE
- **Location:** `features/viewer/ModelViewer.tsx:135-142` (centring), `:200-210` (raycast returns `hits[0].point`, world space)
- **Summary:** The viewer translates the mesh by minus its bbox centre and returns world-space hit points. `HeadLandmarksTool`, `TrimLineDrawer` and `SmoothingTool` send these to the backend unchanged; no `worldToLocal` call exists in the codebase. Full analysis: [GEOMETRY_ENGINE_AUDIT § GEO-01](GEOMETRY_ENGINE_AUDIT.md#geo-01--viewer-and-backend-use-different-coordinate-frames).
- **Recommendation (frontend part):** Return `mesh.worldToLocal(hit.point.clone())`, or do the centring with a parent group and send local coordinates. Add a unit test that loads an off-centre mesh and asserts the round-trip.

### GEO-03 (frontend aspect) — Heatmap requires vertex-count parity
`AsymmetryOverlay.tsx:219-227` rejects the map when `values.length !== position.count`. STL geometry from `STLLoader` is non-indexed (3 vertices per face), while the backend's trimesh merges vertices. The result is that the heatmap never renders for STL. See [GEO-03](GEOMETRY_ENGINE_AUDIT.md#geo-03--asymmetry-map-vertex-order-does-not-match-the-viewer-mesh).

### CLIN-01 / CLIN-08 (frontend aspect)
- `src/components/HeadDynamicsChart.jsx:16-80` hardcodes CVAI severity bands (3.5 / 7 / 10) with labels «Норма / Лёгкая / Средняя / Тяжёлая». This contradicts **PO decision Q2**: no default classification, and thresholds come from clinic protocol settings.
- `src/components/HeadMetricsPanel.jsx:23-41` re-implements `build_head_frame` to draw the slice line, which risks drift from the backend algorithm.
- Hardcoded parameters: `H_SLICE_MIN/MAX` 10–80 (backend auto-search range 20–60), `DEFAULT_DIAG_ANGLE_DEG` 30, `TRAGUS_DIST_MIN/MAX_MM` 40/150 (`HeadLandmarksTool.tsx:25-26`), `DEFAULT_SCALE_MM` 10 (`AsymmetryOverlay.tsx:19`). None of these come from the backend.

Details: [CLINICAL_LOGIC_AUDIT](CLINICAL_LOGIC_AUDIT.md).

### CLIN-07 (frontend aspect) — Age computed twice, with a timezone bug
`lib/patients.ts:24-55` re-implements `compute_infant_age`. `new Date("YYYY-MM-DD")` parses the string as UTC midnight while `getDate()` returns local time, so users in negative-UTC offsets see the age one day off. The backend already returns `age_display`, so the client copy is redundant.

---

## Documentation and tooling mismatches
- README and architecture.md say Next.js 15 and Jest. The actual stack is Next.js **16.2.10** (with `frontend/AGENTS.md` warning about breaking changes) and `node:test` via `npx -y tsx`.
- `features/metrics/index.ts` and `features/trim-lines/index.ts` use `export *` from modules that only have default exports. Those barrels re-export only types and named constants, not the components. This is harmless, but misleading.

## Positive observations
- The UI primitives (`components/ui/*`) are small, typed and consistent.
- The wizard UX states blocked steps and confirmation needs clearly (`HelmetScreen.tsx:327-372`).
- Disclaimers («значения ориентировочные, не клинический вывод») are present and tested.
