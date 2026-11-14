# Current System Architecture (as-is, verified)

> Audit date: 2026-11-06 · Read-only. This describes what the code **does**, not what docs claim.
> Target architecture and sequencing: [BUGS_AND_RISKS § Target architecture](BUGS_AND_RISKS.md#target-architecture)

## 1. Topology

```mermaid
flowchart LR
  B[Browser · Next.js 16 client components] -- "fetch + Bearer JWT (most calls)" --> A[FastAPI · uvicorn]
  B -- "supabase-js: auth (password), storage upload (XHR) & download with user JWT" --> S[(Supabase)]
  A -- "supabase-py · SERVICE-ROLE key (RLS bypassed)" --> S
  A -- "auth.get_user(token) per request" --> S
  A -- "httpx GET arbitrary file_url (if http/https)" --> X[(Any URL)]
  A -. "BackgroundTasks (in-process)" .-> V[validate_mesh + preview]
```

Key facts:
- **All** backend DB/Storage access uses the service-role key (`core/config.py:21`, `core/database.py:20-23`). RLS policies therefore never apply to API traffic; they apply only to the browser's direct Storage calls.
- The browser talks to Supabase directly for login (`app/login/page.tsx:25`), file upload (`app/upload/page.tsx:31-99`, raw XHR to `/storage/v1/object`), and file download (`features/helmet/HelmetScreen.tsx:202`).
- There is no Next.js middleware or server component data fetching; every page is a client component that calls `supabase.auth.getSession()` and redirects.

## 2. Backend layering

```mermaid
flowchart TB
  subgraph api[app/api]
    P[patients] --> SP[services/patient]
    PR[projects] --> SPR[services/project]
    PR --> Z[services/zones]
    W[workflow] --> SW[services/workflow]
    G[geometry] --> ML[mesh_loader] & HM[head_metrics] & AS[asymmetry] & GC[geodesic_curve] & LS[local_smoothing] & U[units] & VER[versioning]
    SC[scans] --> ML & VAL[services/geometry/validator] & PV[preview]
    L[landmarks] -->|direct DB| DB
    HMS[head_measurements] -->|direct DB| DB
    T[trim_lines] -->|direct DB| DB
  end
  SP & SPR & Z & SW & ML & VER -->|get_supabase| DB[(Supabase service role)]
  HM & AS & Z --> HF[head_frame]
  shims[routers/* · geometry/* · dependencies/auth · services/database] -. re-export .-> api
```

- Two styles coexist: patients/projects/workflow/zones use a service layer with injectable `db`; scans/landmarks/trim_lines/head_measurements/geometry routers query the DB inline.
- Services raise `fastapi.HTTPException` (`services/patient.py`, `services/project.py`) — the service layer depends on the web framework.
- No circular imports were found. Shim packages (`app/routers`, `app/geometry`, `app/dependencies`, `app/services/database.py`) only re-export; `app/routers` lacks `workflow`, `app/api/__init__` omits `workflow_router` (main.py imports it directly).
- No global exception handlers; `core/exceptions.py` types are not mapped to HTTP (a `ValidationError` from `services/zones.py` surfaces as 500).
- Long-running work: geodesic runs in the default thread pool with a 25 s `wait_for`; head-metrics, asymmetry and smoothing run **synchronously inside `async def`** handlers, blocking the event loop.

## 3. Request lifecycle (authenticated example: `GET /patients`)

1. Browser reads session from supabase-js local storage, sends `Authorization: Bearer <access_token>`.
2. `HTTPBearer` extracts the token → `get_current_user` calls `db.auth.get_user(token)` on the **service-role client** (network call to Supabase Auth) → then `user_profiles.select(role)` (second call).
3. The handler ignores `user` for filtering and calls `list_patients_service` → `select * from patients` with the service key → **all clinics' patients** returned.
4. Response serialised with `PatientRead` (age computed server-side).

For unauthenticated routes (see SEC-01) step 2 is skipped entirely.

## 4. Coordinate systems (three, not reconciled)

| System | Where | Definition |
|---|---|---|
| **File / scan frame** | Backend (`trimesh.load`) — used by every geometry endpoint | raw vertex coordinates from the uploaded STL/OBJ/PLY, units as authored (mm, cm or m) |
| **Viewer world frame** | Frontend `ModelViewer` | file frame **translated by −bbox centre** (`ModelViewer.tsx:135-142`); raycast points are returned in this frame (`:206-209`) |
| **Head frame** | Backend `head_frame.build_head_frame` and duplicated in `HeadMetricsPanel.jsx:23` | origin = tragus midpoint; X = left→right tragus; Y = towards nasion (Gram–Schmidt); Z = X×Y (up) |

Landmarks, trim anchors and smoothing centres are captured in the **viewer world frame** and consumed by the backend as if they were in the **file frame** (GEO-01). No unit normalisation happens before analysis (GEO-05).

## 5. Data model and versioning

```mermaid
erDiagram
  clinics ||--o{ user_profiles : has
  clinics ||--o{ patients : "clinic_id (nullable)"
  patients ||--o{ scans : has
  patients ||--o{ projects : has
  scans ||--o{ projects : "scan_id"
  scans ||--o| head_landmarks : "unique scan_id"
  scans ||--o{ head_measurements : has
  patients ||--o{ head_measurements : has
  projects ||--o{ project_versions : has
  project_versions ||--o{ project_versions : parent_version_id
  project_versions ||--o{ trim_lines : version_id
  projects ||--o{ head_zones : "cascade"
```

- Landmarks belong to a **scan**, zones to a **project**, trim lines to a **version**; measurements to scan+patient. Nothing ties a measurement to a version or a landmark set.
- A version stores only `mesh_url`. Geometry endpoints always reload the **original scan file**, never the version mesh (GEO-04).
- The UI never creates the initial version (BL-04).

## 6. Geometry pipeline (actual)

```mermaid
flowchart LR
  up[Upload file to Storage] --> reg[POST /scans] --> bg[[BackgroundTasks: download → validate_mesh → create_preview_mesh → update scans]]
  reg --> proj[POST /projects (immediately, regardless of validation)]
  proj --> view[Viewer downloads ORIGINAL file, centres it]
  view --> lm[Landmarks clicked in centred frame → PUT /scans/id/landmarks]
  lm --> hm[POST /geometry/head-metrics: original file + landmarks → head frame → slice → CI/CVAI]
  lm --> am[POST /geometry/asymmetry-map: per merged-vertex values]
  hm --> save[Client POSTs numbers to /scans/id/measurements]
```

Unused or unreachable branches: units detect/convert, zones, trim lines, smoothing, versioning (no UI path).

## 7. Frontend structure

- Route `/projects/[projectId]/viewer` → `HelmetScreen` (6-step wizard: steps 1–3 functional, 4–6 stubs).
- Metrics UI is implemented in untyped `src/components/*.jsx`, wrapped by thin TS files in `features/` and re-exported again from `components/`.
- `lib/api.ts` is the declared single API client, but ≈20 call sites use `fetch` directly; several `api.ts` methods target non-existent paths/payloads (FE-02).
- Session handling: `supabase.auth.getSession()` once per page; token stored in React state, never refreshed.

## 8. CI/CD and deployment

- Backend CI: install unpinned deps → ruff → pytest (excluding `test_rls.py`).
- Frontend CI: `npm ci` → eslint → `tsc --noEmit` → `npm test` (node:test via tsx) → `next build`.
- No deployment pipeline in repo. Frontend target (PO decision Q11): Vercel; staging and production as separate Supabase projects. Backend hosting: **Railway** (PO decision Q11a), staging and production environments.
- No migration validation in CI; migrations are applied manually (`supabase db push` per README).
