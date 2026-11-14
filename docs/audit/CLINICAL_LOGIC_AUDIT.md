# Clinical Logic Audit

> Audit date: 2026-11-06 · Scope: CI, CVAI, CVA, circumference, diagonals, measurement planes, head frame, thresholds, history, algorithm versioning.
> **This audit separates technical correctness (does the code do what it says?) from clinical validation (is what it says clinically right?).** No clinical standard was invented and no threshold was changed. Items tagged **[КЛИНИКА]** need sign-off by the clinic's lead specialist; **[ЮРИСТ]** needs legal review.

## 1. Formula-by-formula review

| Quantity | As implemented (file:line) | Technical status | Clinical validation status / PO decision |
|---|---|---|---|
| Head frame | origin = tragus midpoint; X = TL→TR; Y = (nasion − origin) ⟂ X; Z = X×Y (`head_frame.py:48-76`) | ✅ correct, orthonormal, right-handed, tested | Accepted as the reference frame (PO Q3/Q4). Z=0 plane contains both tragi and nasion. |
| Slice plane | plane z = h in head frame, parallel to tragus–nasion plane (`head_metrics.py:80-83`) | ✅ | PO Q4: max-perimeter plane parallel to head-frame horizontal — **matches** |
| Auto slice level | max perimeter over z ∈ [20, 60] mm, step 2 (`head_metrics.py:125-170`, `clinical_defaults.py:19-23`) | ✅ (perimeter of the longest closed contour) | PO Q3: keep as default — **matches** |
| Width / length | axis-aligned extents of contour along head X / Y (`head_metrics.py:189-190`) | ✅ | — |
| CI | 100·W/L (`head_metrics.py:201`) | ✅ | standard definition |
| Circumference | perimeter of slice contour (`head_metrics.py:51-63,407`) | ✅ (polyline length) | PO Q4: target = match tape OFC; tolerance set by clinic **[КЛИНИКА]**; pilot comparison required |
| Diagonal centre | Shapely centroid of slice polygon (`head_metrics.py:274-279`) | ✅ | PO Q3: contour centroid — **matches** |
| Diagonal angle | ±30° from +Y (`clinical_defaults.py:24`) | ✅ | PO Q3: 30° default, 40° option **[КЛИНИКА]** — option exists via request param but not persisted server-side |
| Diagonal length | chord between nearest boundary hits of opposite rays (`head_metrics.py:205-232,283-293`) | ✅ convex; ⚠️ concave contours may truncate (GEO-13) | — |
| CVA | |A − B| (`head_metrics.py:324`) | ✅ | — |
| **CVAI** | 100·|A − B| / **min(A, B)** (`head_metrics.py:318-326`) | ✅ as documented in code | ❌ **PO Q3: default denominator = larger diagonal (CHOA protocol); min(A,B) as option [КЛИНИКА]** → requirement gap CLIN-03 |
| Asymmetry side | B shorter ⇒ right posterior flattening; A shorter ⇒ left (`head_metrics.py:329-363`), equal if |A−B| < 0.5 mm | ✅ consistent with diagonal labelling | wording & 0.5 mm cut-off need **[КЛИНИКА]** review; ignores frontal bossing |
| Asymmetry map | signed distance to mirrored surface across x=0 (`asymmetry.py:33-85`) | ⚠️ sign depends on outward normals (GEO-07); input frame mismatch (GEO-01) | engineering visualisation; 3 mm threshold is "инженерный ориентир" |
| Infant age | weeks = days//7; months = calendar months (`schemas/patient.py:8-58`) | ✅ backend; ⚠️ TS duplicate off-by-one (CLIN-07) | — |

**Conclusion:** the backend formulas are internally consistent and correctly implemented as documented. Two kinds of problem remain. **Integration defects** (GEO-01, GEO-05) make results wrong in practice. **Product gaps** separate the code from PO decisions Q2 and Q3.

## 2. Threshold matrix (all sources found)

| Source | CVAI | CI | CVA | Used for classification? |
|---|---|---|---|---|
| `core/clinical_defaults.py:9-12` | normal < 3.5; mild 3.5–7; moderate 7–10; severe > 10 | 75–85 (`CI_REFERENCE_*`) | — | **No** (constants unused by logic) |
| `core/clinical_defaults.py:39-50` (`*_TENTATIVE_REFERENCE`) | 3.5 / 7 / **12** | dolicho ≤ 76, brachy ≥ 83 | — | No (exported for tests) |
| `README.md:136-143` | < 3.5; 3.5–**6.25**; > 6.25 | 75–85; severe < 70 or > 90 | < 5; 5–10; > 10 mm | — |
| `docs/architecture.md:166-179` | `CVAI_MILD_THRESHOLD` 3.5, `MODERATE` 6.25, `SEVERE` 10 (**names don't exist in code**) | 75/85 | `CVA_MILD_MM` 5, `CVA_MODERATE_MM` 10 (**don't exist**) | — |
| `frontend/src/components/HeadDynamicsChart.jsx:16-80` | 3.5 / 7 / 10 with labels «Норма / Лёгкая / Средняя / Тяжёлая» | — | — | **Yes — shown to users** |
| `frontend/tests/HeadDynamicsChart.test.tsx:74-117` | asserts the 4 classes | — | — | test locks the behaviour in |

**PO decision Q2:** no set of thresholds is authoritative. The default shows **numbers only**, marked «не клинический вывод». Thresholds come from clinic protocol settings (`clinics.settings`) and are approved by the clinic's lead specialist. Literature sets may be stored as reference presets with their source cited, disabled by default. **[КЛИНИКА]**

---

### CLIN-01 — Thresholds have no single source, and the UI classifies severity by default
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** see the matrix above.
- **Actual:** Four inconsistent definitions exist. The UI shows severity labels and colour bands using hardcoded values, and tests enforce that.
- **Expected (PO Q2):** No classification by default. Clinic-configured thresholds are served by the backend, and presets are stored with their source.
- **Impact:** The UI implies a clinical classification nobody has approved, which is a regulatory and wording risk **[ЮРИСТ]**. Values drift between the UI and the docs.
- **Recommendation:**
  1. Add `clinics.settings jsonb` (protocol: thresholds, denominator, angle, limits) with an admin-only update policy (`clinic_admin`).
  2. Add `GET /clinics/me/protocol`.
  3. Have the UI render classification only when the protocol defines thresholds.
  4. Turn the tentative constants into named presets with citations, disabled by default.
  5. Update `HeadDynamicsChart` and its tests.
- **Dependencies:** DB-12, SEC-05 (roles), FE-01.
- **Regression risk:** Medium. Frontend tests change, and users lose the default colour bands (by design).

### CLIN-02 — Measurement history is client-asserted and not reproducible
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `api/head_measurements.py:63-135`, `schemas/head_measurement.py:15-55`, `frontend/src/components/HeadMetricsPanel.jsx:271-327` (`algorithm_version: "v0.1"` at :303)
- **Evidence:**
  - The server stores whatever numeric values the client posts; nothing is recomputed.
  - `algorithm_version` is a client-supplied default.
  - `params` holds only `diag_angle_deg`, `slice_height_mm`, `auto_slice` and `manual_slice_height`. It lacks `z_min`, `z_max`, `step`, the CVAI denominator, landmarks, version ID, mesh hash and library versions.
  - `patient_id` may differ from the scan's patient (`:86-88`).
- **Expected (PO Q3):** All parameters are stored in each measurement's `params` together with `algorithm_version`.
- **Impact:** History can't be trusted or reproduced; follow-up comparisons (scenario S3) may compare numbers produced by different landmarks or parameters without anyone noticing.
- **Recommendation:**
  - Make `POST /versions/{id}/measurements` compute server-side from the stored version mesh, landmark snapshot and clinic protocol.
  - Persist full provenance, including a server-owned `ALGORITHM_VERSION` constant that is bumped on any methodology change.
  - Make records immutable.
- **Dependencies:** GEO-04, GEO-11, DB-07, DB-13.
- **Regression risk:** Medium (the API contract changes).

### CLIN-03 — CVAI denominator and parameters differ from the decided protocol
**Severity:** Medium · **Status:** CONFIRMED-CODE (requirement gap)
- **Location:** `services/head_metrics.py:309-326`, `api/geometry.py:312-318`
- **Actual:** The denominator is hardcoded to `min(A,B)`. Angle, z-range and step are request parameters; the denominator and centre are not. Nothing is persisted.
- **Expected (PO Q3):** All four parameters (denominator, angle, centre, slice) are configurable. The default denominator is the **larger diagonal (CHOA)**, with `min(A,B)` as an option; angle 30° by default, 40° as an option. The final protocol is fixed after the clinic responds **[КЛИНИКА]**.
- **Impact:** Numerically, `|A−B|/max` is smaller than `|A−B|/min` by the factor min/max. For A = 140 mm and B = 130 mm, CVAI is 7.69% by min and 7.14% by max. Switching the default changes every reported CVAI.
- **Recommendation:** Add a `cvai_denominator: "max" | "min"` parameter, sourced from the clinic protocol and stored in params. Bump `algorithm_version`. **Do not** silently recompute stored history.
- **Dependencies:** CLIN-01, CLIN-02.
- **Regression risk:** Medium: existing tests assert min-denominator values.

### CLIN-04 — Circumference vs tape OFC
**Severity:** Medium · **Status:** RECOMMENDATION / clinical validation
- **Actual:** "Circumference" is the planar slice perimeter at the auto or manual level, which is not a tape-around measurement.
- **Expected (PO Q4):** Matches tape OFC within a clinic-set tolerance; verified in a pilot against manual measurements **[КЛИНИКА]**.
- **Recommendation:** Label it «Периметр сечения (оценка ОГ)» until validated, and write a pilot protocol (sample size, Bland–Altman analysis, tolerance) — DOC-05.
- **Dependencies:** GEO-01, GEO-05 (results must first be technically correct).

### CLIN-05 — Clinical and engineering numbers hardcoded outside `clinical_defaults.py`
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:**

| Value | Location |
|---|---|
| 0.5 mm "symmetric" cut-off | `services/head_metrics.py:332` |
| MIN_MESH_FACES 1000, MIN/MAX_SCALE 50/5000 mm | `services/geometry/validator.py:10-12` |
| smoothing radius ≤ 200 mm; defaults 15 / 0.5 / 3 duplicated | `api/geometry.py:126-128,159` |
| preview target 50 000 faces | `services/geometry/preview.py:6` |
| geodesic timeout 25 s (twice) | `core/config.py:24`, `api/geometry.py:50` |
| H_SLICE 10–80, default 30, diag 30° | `src/components/HeadMetricsPanel.jsx:18-21` |
| tragus distance 40–150 mm | `features/helmet/HeadLandmarksTool.tsx:25-26` |
| colour scale ±10 mm (backend threshold 3 mm) | `features/helmet/AsymmetryOverlay.tsx:19` |
| CVAI bands | `src/components/HeadDynamicsChart.jsx:16-20` |

- **Expected (AGENTS.md):** «Не хардкодь числа CVAI/CI/CVA в сервисах». The PO Q8 limits (10 mm add, 5 mm remove) also belong in `clinical_defaults.py`.
- **Recommendation:** Move every value into `clinical_defaults` (engineering values) or the clinic protocol (clinical values), and expose the UI-relevant ones through an API.
- **Regression risk:** Low.

### CLIN-06 — Landmark lifecycle not enforced server-side
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `api/landmarks.py:32-79`, `services/workflow.py:217-298`, `services/head_frame.py:104-156`
- **Evidence:**
  - Upserting landmarks doesn't reset workflow flags, measurements, zones or asymmetry; that happens only if the UI goes through the confirm dialog (`check-step` with `confirmed=True`).
  - Coordinates aren't checked against the mesh (distance to surface, inside bbox).
  - The PCA estimate (`source="auto"`) has no endpoint.
  - The landmark row's `updated_at` is never refreshed.
- **Expected (PO Q7):** Each version holds a landmark snapshot, so a change creates new state instead of silently mutating it.
- **Recommendation:**
  - Version landmark sets.
  - Have a server-side state machine invalidate downstream flags whenever landmarks change.
  - Validate that points lie within ε of the surface.
- **Dependencies:** DB-13, BL-01.
- **Regression risk:** Low.

### CLIN-07 — Age calculation duplicated; edge cases
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `frontend/lib/patients.ts:24-55`; `backend/app/schemas/patient.py:41-42,70-74`; `core/clinical_defaults.py:52-61`
- **Evidence:**
  - The TS version parses a date-only string as UTC and reads it back in local time, an off-by-one risk.
  - A future `birth_date` is accepted and displayed as «0 нед.» rather than rejected.
  - `HELMET_AGE_*` constants are defined but never used.
- **Recommendation:**
  - Use the server's `age_display` only.
  - Validate `birth_date ≤ today`.
  - Decide whether age windows are a protocol setting **[КЛИНИКА]**.
- **Regression risk:** Low.

### CLIN-08 — Duplicated head-frame math and direction wording
**Severity:** Low · **Status:** CONFIRMED-CODE
- `src/components/HeadMetricsPanel.jsx:23-41` duplicates `build_head_frame` for 3D drawing. The backend should return the frame (origin, R) with its metrics.
- The texts «уплощена / срезана» are clinical interpretations generated by the algorithm **[КЛИНИКА]**. Per PO Q10, avoid «диагностика»/«лечение» (none found in code); «краниальной терапии» appears in `app/patients/page.tsx:96`, `schemas/patient.py:15` and `clinical_defaults.py:52`, and is flagged for **[ЮРИСТ]** review (DOC-06).

## 3. Frontend ↔ backend discrepancies

| Topic | Backend | Frontend |
|---|---|---|
| Head frame | `head_frame.py` | re-implemented in `HeadMetricsPanel.jsx` |
| Coordinates | file frame | viewer-centred frame (GEO-01) |
| Slice range | auto 20–60 mm | manual slider 10–80 mm |
| Severity | none (constants unused) | 4-class CVAI classification |
| Algorithm version | none server-side | client sends "v0.1" |
| Age | `compute_infant_age` | `calculateInfantAge` (TZ bug) |
| Asymmetry threshold | 3 mm | colour scale ±10 mm |

## 4. Algorithm versioning — current state and requirement
- **Current:** `head_measurements.algorithm_version` is free text, defaulting to `'v0.1'`, and set by the client. No other result type (asymmetry, zones, versions) carries a version.
- **Required (PO Q3, Q10):** A server-owned semantic version per algorithm (`head_metrics`, `asymmetry`, `geodesic`, `offset`), a changelog in `docs/`, and inclusion in every persisted result and in exports.
