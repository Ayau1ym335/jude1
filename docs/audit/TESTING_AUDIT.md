# Testing Audit

> Audit date: 2026-11-06 · No tests were modified.
> Executed (read-only, `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`): `pytest tests/ -q` → **116 passed, 5 warnings in 21.7 s**. `ruff check .` → clean; `ruff format --check .` → 75 files formatted. The frontend suite was not executed: the `npm test` script runs `npx -y tsx`, which may fetch packages from the network.

## 1. Key conclusion

A **fully green suite coexists with seven confirmed Critical defects** (SEC-01, SEC-02, SEC-03, DB-01, GEO-01, GEO-02, BL-01). The tests check pure functions on idealised inputs. Integration seams — HTTP auth, the DB schema, the viewer↔backend coordinate frames and vertex ordering — are not tested at all.

## 2. Coverage map

| Module / feature | Unit | API (TestClient) | DB / RLS integration | Frontend | E2E |
|---|---|---|---|---|---|
| head_frame | ✅ strong | — | — | — | — |
| head_metrics | ✅ strong (4 synthetic heads, rotation) | ⚠️ `/head-metrics` 2 cases | — | ✅ SSR render | — |
| asymmetry | ✅ | ❌ | — | ✅ colour map fns | — |
| geodesic_curve | ⚠️ weak (no order/endpoint asserts) | ❌ | — | — | — |
| local_smoothing | ✅ | ❌ | — | — | — |
| units | ✅ | ❌ `/detect-units`, `/convert-units` | — | — | — |
| zones | ✅ | ❌ | — | — | — |
| workflow service | ✅ (mocked) | ❌ | — | ✅ step list | — |
| patients / projects | ⚠️ | ⚠️ mocked | ❌ | — | — |
| scans + background validation | ❌ | ❌ | ❌ | — | — |
| validator / preview | ❌ | — | — | — | — |
| landmarks | ❌ | ❌ | ❌ | ⚠️ render | — |
| trim_lines | ❌ | ❌ | ❌ | — | — |
| versioning | ❌ | ❌ | ❌ | — | — |
| head_measurements | — | ✅ mocked (incl. one 401) | ❌ | ✅ chart | — |
| auth (`get_current_user`, `require_role`) | ⚠️ `require_role` only | ⚠️ one route | — | — | — |
| RLS policies | ❌ (string grep only) | — | ❌ | — | — |
| `lib/api.ts` contract | — | — | — | ❌ | — |
| ModelViewer (raycast, centring) | — | — | — | ❌ | ❌ |

---

### TEST-01 — Green suite while critical paths are broken
**Severity:** High · **Status:** CONFIRMED-EXEC
- **Evidence:** 116 tests pass. None exercises an unauthenticated request to the open routes, a real Postgres schema, an off-centre scan, a multi-point geodesic order check, or an STL vertex-parity check.
- **Impact:** CI gives false confidence, and refactors that touch these seams have no safety net.
- **Recommendation:** Write **characterisation and regression tests first** for each P0/P1 fix (see §4). Each test must fail on today's code and pass after the fix.
- **Dependencies:** all P0–P1 items.

### TEST-02 — "RLS tests" don't test RLS
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `backend/tests/test_rls.py:18-92`; `backend/tests/test_infant_patients.py:291-374`
- **Evidence:**
  - `test_rls.py` concatenates all migration SQL and asserts that strings such as `"alter table patients enable row level security;"` and `"auth.uid()"` are present.
  - `test_rls_isolation_patients_multi_tenant` builds a MagicMock that **pre-filters rows by clinic in Python**, then asserts the API returns the filtered rows. It would pass even if no RLS existed.
  - CI excludes `test_rls.py` (`.github/workflows/backend.yml:33-35`), and cleanup_report.md claims it "needs live Supabase". Both are wrong: it needs only the filesystem.
- **Expected:** Policies are verified against a real Postgres instance with real JWT claims.
- **Recommendation:**
  - Run `supabase start` (local) in CI, apply all migrations, and seed two clinics and users.
  - Use pgTAP or pytest with two user-scoped clients to assert cross-clinic SELECT/INSERT/UPDATE/DELETE are denied, for every table and for Storage.
  - Re-enable `test_rls.py`, or remove it once the real tests exist.
- **Dependencies:** SEC-02, DB-04 (migrations must apply cleanly).
- **Regression risk:** None.

### TEST-03 — Geodesic tests cannot detect the stitching bug
**Severity:** High · **Status:** CONFIRMED-EXEC
- **Location:** `backend/tests/test_geodesic_curve.py:25-63`
- **Evidence:** The tests check only type, shape and non-emptiness, plus "no gaps" via `diffs < 2.0` on a **unit** icosphere, where 2.0 equals the sphere's diameter, so the check can never fail. The executed reproduction (GEO-02) showed a 141 mm jump on an 80 mm-radius sphere, and the existing tests still pass.
- **Recommendation:** Assert that:
  - `curve[0]` equals anchor 0;
  - `curve[-1]` equals the last anchor;
  - each anchor appears in order;
  - the maximum step is at most 1.5 × the mesh's maximum edge length;
  - the total length is at most 1.05 × the sum of pairwise geodesic distances.

### TEST-04 — Missing API tests and auth matrix
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:** No TestClient tests for `/scans` (including `process_scan_validation`), `/scans/{id}/landmarks`, `/trim-lines`, `/projects/{id}/versions`, `/projects/{id}/zones*`, `/projects/{id}/workflow/*`, `/geometry/geodesic-curve`, `/apply-smoothing`, `/asymmetry-map`, `/detect-units` or `/convert-units`. Only one 401 test exists.
- **Recommendation:**
  - Add a parametrised test that iterates `app.routes` and asserts 401 without a token for every route except `/health` and `/docs`.
  - Add per-endpoint happy and error cases.
  - Add a test that the response matches its `response_model`.

### TEST-05 — Mocks don't model the schema
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:** Tests build deep `MagicMock` chains (`table().select().eq().maybe_single().execute().data`). These accept any column and any value, so the CHECK violations (DB-02, DB-03) and missing columns (DB-01, DB-04) are invisible. Patching module-level `get_supabase` in several modules is brittle (`test_infant_patients.py:231-236`).
- **Recommendation:**
  - Introduce repository interfaces with in-memory fakes for unit tests.
  - Add a small integration layer against local Supabase for schema-sensitive paths: insert scan with each `scan_source`, versions with each `author_type`, the landmarks upsert, and the scan status update with preview fields.

### TEST-06 — Frontend tests are render-string checks only
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `frontend/tests/*.test.tsx`; `package.json` script `test`
- **Evidence:**
  - The tests use `node:test` with `ReactDOMServer.renderToString` and assert on substrings or pure helpers.
  - There are no interaction tests, no `lib/api.ts` contract tests and no ModelViewer tests.
  - The tests import the `components/` duplicates (`tests/HeadMetrics.test.tsx:11-12`), so the `features/` copies are untested.
  - README and cleanup_report describe "Jest", which isn't installed.
- **Recommendation:**
  - Use Vitest with React Testing Library for components.
  - Add contract tests that validate request and response shapes against the backend OpenAPI schema (after FE-02).
  - Add a headless three.js test for `worldToLocal` round-trips.
  - **Playwright e2e for S1, S2 and S3 only** (approved P4 scope).

### TEST-07 — Idealised fixtures hide real-world failures
**Severity:** Low · **Status:** CONFIRMED-CODE
- **Evidence:**
  - Every synthetic head and sphere is centred at the origin and closed (watertight), with consistent winding (`tests/test_head_metrics.py`, `test_asymmetry.py`, `test_zones.py`).
  - There are no open-neck, metre-scale, inside-out, duplicate-vertex STL or multi-part OBJ fixtures.
  - The performance test (`test_asymmetry.py:242-260`) prints timings but asserts nothing.
  - There is no golden corpus.
- **Recommendation:**
  - Build a **golden regression corpus**: 5–10 synthetic but realistic heads (open neck, off-centre, mm/cm/m), plus anonymised real scans once a contract permits (PO Q10: synthetic only until then).
  - Store expected metrics with tolerances and the algorithm version.
  - Fail CI on drift.

## 3. Incorrect or weak mocks — list
| Test | Problem |
|---|---|
| `test_infant_patients.py::test_rls_isolation_patients_multi_tenant` | mock performs the isolation it claims to test |
| `test_projects.py::test_create_project_inserts_afo_type_to_db` | locks in legacy `afo_type` (to be dropped, Q12) |
| `test_head_measurements.py` | accepts client-provided numbers as truth (CLIN-02 behaviour locked in) |
| `test_workflow.py` | mocks `head_landmarks` presence; does not test that flags are set by real operations (BL-01/02) |
| `HeadDynamicsChart.test.tsx:74-117` | locks in default severity classification contradicting Q2 |

## 4. Tests to write before each planned fix (fail-first)
| Fix | Test |
|---|---|
| SEC-01 | route-walker 401 test |
| SEC-02/03 | two-clinic RLS + Storage integration tests |
| DB-01..04 | schema integration tests on a fresh DB built from migrations |
| GEO-01 | off-centre scan: metrics equal centred-scan metrics (±0.1 mm / ±0.05 %) |
| GEO-02 | ordering/endpoint/step-size asserts |
| GEO-03 | STL round-trip: `len(values)` maps to displayed vertices |
| GEO-04 | smoothing twice → second result derived from first version |
| GEO-05 | metre/cm scan → detected, confirmed, converted, then validated |
| GEO-07 | open-neck fixture accepted; inside-out fixture detected |
| BL-01/02 | flags only change via server operations; PATCH cannot set flags |
| CLIN-02/03 | measurement recomputed server-side; params include denominator; `algorithm_version` server-owned |

## 5. Proposed test strategy
- **Unit** (pytest, fast, deterministic): pure geometry and clinical functions, plus a golden corpus with tolerances.
- **Integration** (pytest + local Supabase in CI): RLS, Storage policies, schema constraints, RPC transactions.
- **API**: TestClient with dependency overrides only for auth identity; repositories hit the integration DB.
- **Frontend**: Vitest + RTL; contract tests generated from OpenAPI.
- **E2E**: Playwright for S1 primary intake, S2 design and S3 follow-up visit only, against staging (a separate Supabase project, Q11), using synthetic data only (Q10).
- **Gates**: coverage reports (no hard threshold initially), migration apply check, `pip-audit`, `npm audit --omit=dev`, secret scanning.
