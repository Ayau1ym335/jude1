# Backend Audit

> Audit date: 2026-11-06 · Scope: `backend/app`, `backend/requirements.txt`, `backend/scripts`
> Access-control and DB findings: [DATABASE_AND_SECURITY_AUDIT](DATABASE_AND_SECURITY_AUDIT.md) · Geometry: [GEOMETRY_ENGINE_AUDIT](GEOMETRY_ENGINE_AUDIT.md)

Status legend: **CONFIRMED-EXEC** (reproduced), **CONFIRMED-CODE** (certain from source), **CONFIRMED-SCHEMA** (code vs migrations), **ASSUMPTION**, **RECOMMENDATION**.

## Summary

The backend is small and readable. Its clinical math modules are well documented, and the suite passes: 116 tests, ruff clean. It has three architectural problems:

- **Access control.** Auth is opt-in per route, and the DB client runs with the service role (SEC-01, SEC-02, documented in the DB/Security audit).
- **Layering does not follow the project rules.** AGENTS.md describes `Settings`, `AppError` and `PermissionError`, which do not exist. Half the routers query the DB inline.
- **Operational fragility.** Dependencies are unpinned, background jobs run in-process, there is no logging, and CPU-heavy work blocks the event loop.

---

### BE-01 — AGENTS.md backend rules do not match the code
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `backend/app/core/config.py:1-24`, `backend/app/core/exceptions.py:1-29`, `backend/app/main.py`, `backend/app/services/patient.py:12,53-62`, `backend/app/services/project.py:12`
- **Evidence:**
  - AGENTS.md says "Конфиг → `app/core/config.py` (`Settings`, pydantic-settings)". In fact `config.py` uses `os.getenv`, and `pydantic-settings` is not in `requirements.txt`.
  - AGENTS.md says "Используй `AppError`, `NotFoundError`, `PermissionError`". In fact `exceptions.py` defines `JudeError`, `NotFoundError`, `ValidationError` and `ProcessingError`, and only `services/zones.py` uses any of them.
  - `main.py` registers no exception handlers.
  - The services raise `fastapi.HTTPException` directly.
- **Actual:** The rules that contributors and AI agents follow describe a codebase that doesn't exist. Error mapping is ad hoc, and each router has its own try/except-to-502 blocks.
- **Expected:** One typed settings object; one domain-exception hierarchy mapped to HTTP status codes by global handlers; services that don't depend on FastAPI.
- **Impact:** New code reproduces the inconsistency, and a zone validation error surfaces as an HTTP 500. The services can't be reused from a worker process.
- **Recommendation:**
  1. Introduce `Settings(BaseSettings)` covering Supabase URL/keys, CORS origins, timeouts and environment name.
  2. Add `AppError → NotFoundError / PermissionError / ValidationError / ConflictError`, with handlers registered in `main.py`.
  3. Have services raise domain errors only.
  4. Update AGENTS.md after the code change, not before.
- **Dependencies:** BE-03, P3 of the refactoring plan.
- **Regression risk:** Medium. HTTP status codes and messages change, and tests that assert on `detail` strings must be updated.

### BE-02 — Unpinned dependencies, dev tools in runtime deps, missing packages
**Severity:** High · **Status:** CONFIRMED-CODE / CONFIRMED-EXEC
- **Location:** `backend/requirements.txt:1-15`
- **Evidence:**
  - Not one of the 15 entries carries a version specifier.
  - `ruff`, `pytest` and `httpx` (used only for tests) are mixed into the runtime list.
  - `fast_simplification` is missing. trimesh 4.12.2 requires it for `simplify_quadric_decimation`; the import fails, as shown by the executed `create_preview_mesh` returning `None`.
  - `pydantic-settings` is missing (see BE-01).
- **Actual:** Every CI run and deploy resolves the latest versions. The installed trimesh is 4.12.2, but nothing records that.
- **Expected:** Reproducible builds, which matter here because changes in geometry libraries (trimesh, shapely, pygeodesic, numpy) can alter clinical numbers.
- **Impact:** Measurements may not be reproducible across deployments (GEO-11). The preview feature is silently broken (GEO-06). A dependency release can turn CI red without any code change.
- **Recommendation:** Split into `requirements.in` and `requirements-dev.in`, compile locked files with `pip-compile` or `uv`, add `fast_simplification`, and record library versions in each measurement's provenance (CLIN-02).
- **Dependencies:** GEO-06, GEO-11, CI-01.
- **Regression risk:** Low when pinned to the currently installed versions.

### BE-03 — Inconsistent layering: inline DB access in five routers
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `api/scans.py:43-79,156-180`, `api/landmarks.py:22-115`, `api/trim_lines.py:33-92`, `api/head_measurements.py:29-178`, `api/geometry.py:254-275,369-393`
- **Evidence:** These routers call `get_supabase().table(...)` directly. Patients, projects, workflow and zones go through services. The geometry router fetches landmarks inline twice (duplicated block).
- **Actual:** Two styles coexist, and access-control logic (once added) would have to be repeated in each router.
- **Expected:** Routers handle request and response only, as the docstring of `api/patients.py:4-6` itself says.
- **Impact:** Tenant filtering is hard to add consistently (SEC-02), the code is duplicated, and tests must patch module-level `get_supabase` in several places.
- **Recommendation:** Add `ScanService`, `LandmarkService`, `TrimLineService`, `MeasurementService` and `GeometryService`, each taking a request-scoped DB client built from the user's JWT.
- **Dependencies:** SEC-02, BE-01.
- **Regression risk:** Medium; covered if API tests are added first (TEST-04).

### BE-04 — Obsolete shims and stale module headers
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `app/routers/*.py` (7 files), `app/geometry/*.py` (4), `app/dependencies/auth.py`, `app/services/database.py`, `app/api/__init__.py:5-25`, `app/services/versioning.py:6-7,40,56-62`, `app/api/scans.py:7-8`, `app/schemas/scan.py:36`
- **Evidence:**
  - The shim packages only re-export. `routers/` has no `workflow` shim, and `api/__init__` omits `workflow_router`.
  - `versioning.py` describes itself as "⚠️ СТАТУС: ЗАГЛУШКА — НЕ ЗАВЕРШЕНА" and refers to bucket `"scans"`, yet the code is implemented and uses `scan-files`.
  - `scans.py` says validation "сюда пока НЕ подключена" (is not connected here yet), but lines 75-77 do connect it.
  - `schemas/scan.py` defines a class named `ValidationError` that shadows the domain exception name.
- **Actual:** Readers are misled about what's live, and imports can go through 2–3 indirection layers.
- **Expected:** One import path per symbol, and headers that match the code.
- **Impact:** Maintenance cost, plus wrong conclusions by new developers and AI agents.
- **Recommendation:** Point test imports at `app.core.auth`, then delete the shims; fix the headers; rename the schema class to `ScanValidationIssue`.
- **Dependencies:** None.
- **Regression risk:** Low (import-path changes only; caught by tests).

### BE-05 — In-process background validation, no logging, no retry
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `api/scans.py:74-77,82-159`, `services/geometry/preview.py:37`
- **Evidence:** Validation runs through FastAPI `BackgroundTasks` in the API process. Failures are reported with `print()` (`scans.py:135,159`, `preview.py:37`). There is no `logging` configuration anywhere in `app/`.
- **Actual:**
  - A restart or crash during validation leaves the scan `pending` forever.
  - The status update failure from DB-01 is swallowed.
  - Validation of large meshes consumes API worker CPU.
- **Expected:** A durable job with status transitions (`pending → processing → valid | invalid | failed`), retries, and structured logs carrying the scan ID.
- **Impact:** Scans can be stuck with no operator visibility, and API latency degrades during uploads.
- **Recommendation:** A job table (or Supabase queue / a Redis-backed worker), a worker process using the same geometry package, and `logging` with JSON formatting.
- **Dependencies:** DB-01, GEO-06, target architecture (worker).
- **Regression risk:** Medium.

### BE-06 — Configuration and schema hygiene
**Severity:** Low · **Status:** CONFIRMED-CODE
- **Location:** `backend/.env.example:1-3`, `README.md:86-91`, `core/config.py:13-18`, `.github/workflows/backend.yml:36-40`, `schemas/head_measurement.py:80`, `schemas/landmark.py:79`, `schemas/scan.py:60`, `schemas/trim_line.py:55`
- **Evidence:**
  - `.env.example` lists `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`.
  - README asks for `SUPABASE_KEY` and `SECRET_KEY`, neither of which is read anywhere.
  - `config.py` prefers `.env.local`, while README says `.env`.
  - CI sets the unused variables.
  - Four schemas use Pydantic v1 `class Config`, triggering the warnings seen in the test run.
  - The geodesic, smoothing, asymmetry and workflow `set-flag` endpoints have no `response_model`.
- **Impact:** Onboarding errors, deprecation warnings, and an OpenAPI document that is incomplete for client generation.
- **Recommendation:** Fold this into the `Settings` work. Use `model_config = ConfigDict(...)` and declare response models everywhere.
- **Dependencies:** BE-01, FE-02 (generated client).
- **Regression risk:** Low.

### SEC-06 — Remote token introspection on every request
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `core/auth.py:39-72`
- **Evidence:** `db.auth.get_user(token)` is a network call, followed by a `user_profiles` query. Both run for every protected request, with no caching. `except Exception` maps any failure, including Supabase outages, to 401.
- **Actual:** Each request adds two round-trips, and an Auth outage looks to users as if they were logged out.
- **Expected:** Local JWT verification against the project JWKS or secret (audience and expiry checks), with the profile and clinic loaded once per request.
- **Impact:** Latency, Supabase rate limits, and confusing errors.
- **Recommendation:** Verify locally with `python-jose` or `pyjwt` using the Supabase JWKS. Separate the 401 (invalid token) case from 503 (auth provider unavailable).
- **Dependencies:** SEC-01/02.
- **Regression risk:** Low.

### SEC-07 — Internal error details leaked to clients
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** for example `api/scans.py:64,172`, `api/geometry.py:87,113,171,188,211,286,303,402,421`, `api/trim_lines.py:61,90`, `services/patient.py:57,84,107`, `services/project.py:41,114,141`
- **Evidence:** `HTTPException(..., detail=str(exc))` or f-strings with `{exc}`, and storage paths included in messages (`versioning.py:95`).
- **Impact:** PostgREST and SQL error text, storage paths and stack-derived messages reach the browser.
- **Recommendation:** Return stable error codes plus user-facing Russian messages, and log the details server-side with a correlation ID.
- **Dependencies:** BE-01, BE-05.
- **Regression risk:** Low.

### SEC-08 — Unbounded inputs on compute endpoints (DoS surface)
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `api/geometry.py:55-58` (`click_points` unbounded), `:122-128` (`intensity`, `iterations` unvalidated), `:312-318` (`step`, `z_min`, `z_max` unvalidated), `services/head_metrics.py:148` (`np.arange(z_min, z_max, step)`)
- **Evidence:**
  - `iterations=10**6` or `step=1e-6` produce near-infinite loops.
  - `asymmetry-map` serialises one float per vertex, which is several MB for 250k vertices.
  - Combined with SEC-01, none of this requires authentication.
- **Impact:** A single request can pin a CPU core, and the geodesic `wait_for` timeout does not cancel the worker thread (GEO-09).
- **Recommendation:** Pydantic `Field(ge, le)` bounds sourced from `clinical_defaults`, a maximum number of anchor points, a binary or compressed response for per-vertex data, and per-user rate limits.
- **Dependencies:** SEC-01, GEO-09.
- **Regression risk:** Low.

### SEC-09 — CORS policy hardcoded and over-broad in production
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `main.py:20-33`
- **Evidence:**
  - `allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$"` is active in every environment, with `allow_credentials=True`.
  - The production origin `https://jude-cij6.vercel.app` is hardcoded.
  - Vercel preview URLs are not covered.
- **Expected (PO Q11):** Separate staging and production configurations.
- **Recommendation:** Read allowed origins from `Settings` per environment, and enable the localhost regex in dev only.
- **Dependencies:** BE-01, CI-02.
- **Regression risk:** Low.

### GEO-09 (backend aspect) — CPU-bound work in `async def` handlers
See [GEOMETRY_ENGINE_AUDIT § GEO-09](GEOMETRY_ENGINE_AUDIT.md#geo-09--concurrency-and-performance-of-geometry-endpoints). Summary: `asymmetry_map_endpoint`, `head_metrics_endpoint` and `apply_smoothing_endpoint` are `async def` but call synchronous, CPU-heavy code and a synchronous Supabase client, which blocks the event loop for every user.

---

## Positive observations
- The clinical math modules (`head_frame`, `head_metrics`, `asymmetry`, `zones`) are pure functions with clear docstrings and explicit failure modes (`ValueError` with Russian messages).
- Landmark coordinates are validated as finite numbers (`schemas/landmark.py:20-34`).
- The geodesic timeout and executor offload prevent total event-loop starvation for that endpoint.
- Ruff lint and format are clean.
