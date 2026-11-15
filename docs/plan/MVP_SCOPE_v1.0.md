# MVP Scope v1.0 — Jude cranial remolding helmet (CRO/CRH) design software

| Field | Value |
|---|---|
| Document | MVP_SCOPE_v1.0.md |
| Version / date | v1.0 · 2026-11-15 |
| Stage | Implementation Planning & Development Roadmap |
| Status | Draft for ratification. Scope decisions IDR-35/IDR-32 taken under the product owner's delegation of 2026-11-15 ("all questions and decisions are delegated"); they become final when XC-FND-01 (decision record) is countersigned. |
| Baseline | FUNCTION_CATALOG_v1.0 (226 rows), FUNCTION_REQUIREMENT_TRACEABILITY_v1.0, RTM v0.3 (200 rows, 174 MVP), FUNCTIONAL_SPECIFICATION_v1.0, TECHNICAL_DESIGN_v1.0 set, DR-2026-11-12 |
| Companions | WORK_BREAKDOWN_STRUCTURE_v1.0.csv (every function → tasks), IMPLEMENTATION_PLAN_v1.0.md §6 (decisions) |
| Boundary | The MVP supports a qualified technician in a documented workflow. It does not diagnose, decide candidacy, prescribe correction, guarantee fit or validate outcomes (STK-05, FR-082, SAF-11). Geometric checks are not evidence of clinical suitability. |

## 0. Summary

- **One end-to-end workflow (WF-MVP-01):** anonymised infant head scan (STL/OBJ/PLY from Artec Studio) → integrity gate → recorded cleanup → landmarks and confirmed anatomical frame → CI/CVA/CVAI/HC under explicit definitions → positive-mould design (closure/base, global adjustments, correction/relief zones) → review (deviation + geometric validity) → hash-bound approval with attached prescription → released binary STL + manifest with re-import check → audit trail.
- **Scope by function (159 catalogue functions):** MVP-Core **127**, MVP-Should **19**, Next version (v1.1) **8**, Deferred **5**. All 67 subfunctions belong to MVP functions and are planned as subtasks.
- **Requirement coverage:** all **174/174** MVP requirements of RTM v0.3 are covered by at least one MVP task; MVP-Core alone covers **166/174** — the remaining 8 (FR-060, FR-062, FR-092, FR-110, FR-181, INT-06, UR-07, UR-10) are themselves *Should* requirements served only by MVP-Should functions.
- **Promotions:** 7 *Should* functions are promoted to MVP-Core because a Must function, a release gate or a safety control depends on them (§3).
- **Effort:** MVP-Core 608.3 ideal person-days most likely (PERT 641.7); MVP-Should 69.5 (PERT 73.3). Totals and ranges in IMPLEMENTATION_PLAN §8.
- **Cut line:** if capacity runs short, MVP-Should functions are dropped in the order of §4 at the RC1 feature freeze (XC-REL-01); nothing in MVP-Core depends on them (checked: 0 Core→Should task edges).

## 1. MVP workflow WF-MVP-01 and the functions that realise it

| Step | User | Trigger → output | MVP-Core functions | MVP-Should additions |
|---|---|---|---|---|
| S1 Case | Clinic admin | New infant referral → case with consent reference | FN-CAS-01, -02, -03, -04; FN-IAM-01…05 | FN-CAS-05 |
| S2 Prescription | Technician | Prescription document received → file attached (SHA-256) | FN-CAS-06, -07 | — |
| S3 Upload | Technician | Artec export → original stored, parsed, mm | FN-SCN-01…04, FN-KIO-01…05, FN-KFR-01, FN-CFG-08 | FN-SCN-08, FN-SCN-09 |
| S4 Integrity gate | Technician | Parsed scan → integrity report + gate | FN-SCN-05…07, FN-KVL-01…07 | FN-SCN-10 |
| S5 Cleanup | Technician | Gate warnings → recorded remove-faces ops | FN-SCN-11, FN-KOP-01, FN-ANA-05, FN-UIX-05 | FN-KOP-02, FN-KOP-03, FN-KMS-06 |
| S6 Anatomy | Technician | Prepared scan → landmarks → confirmed frame | FN-ANA-01…04, FN-KAN-01/02, FN-KFR-02/03, FN-CFG-06 | FN-KAN-03 |
| S7 Measurement | Technician | Confirmed frame + chosen definition → CI, CVA, CVAI, HC | FN-MEA-01…04, FN-KMS-01…05, FN-CFG-05 | — |
| S8 Design | Technician | Design created → op list edited → positive regenerated | FN-DES-01…06, FN-KOP-04…06, -08…11, -13, FN-KRP-01…04 | FN-KOP-07, FN-KOP-12, FN-DES-07 |
| S9 Review | Technician | Saved version → deviation map + validity panel | FN-REV-01…03, FN-REV-06, FN-KCP-01/02/04, FN-UIX-04 | FN-KCP-03, FN-REV-05 |
| S10 Approval | Technician | Review passed + checklist + prescription → approval record | FN-REV-04 | — |
| S11 Export | Technician | Approved version → STL + manifest, re-import ≤ 1e-4 mm, release | FN-EXP-01…03, FN-KFR-04, FN-KIO-06/07, FN-KEX-01/02 | — |
| S12 Records | Clinic admin | Any time → audit view, CSV, verification | FN-AUD-01…06, FN-BLB-01…04, FN-JOB-01…04, FN-API-01/02, FN-CFG-01/02/04/07, FN-CAS-08 | FN-RPT-01…03, FN-IAM-06, FN-CFG-03, FN-UIX-06 |
| Cross-cutting | QA / ops | CI, fixtures, oracles, security, backup, pilot evidence | FN-OPS-01…12, FN-UIX-01…03 | — |

## 2. Inclusion and exclusion criteria

### 2.1 Inclusion criteria (a function is MVP-Core if **any** applies)

| ID | Criterion | Source |
|---|---|---|
| IC-01 | Its RTM priority is *Must* with release MVP | RTM v0.3 |
| IC-02 | A MVP-Core function depends on it and the dependency cannot be made optional without changing an approved requirement | FUNCTION_CATALOG depends_on |
| IC-03 | It is a release gate in an approved decision (e.g. SD-04 CVSS ≥ 7.0 blocks a release) | DR-2026-11-12 |
| IC-04 | It is a safety control on technician input or on stored records (SAF-xx, SEC-03 tamper evidence) | RTM SAF/SEC rows |
| IC-05 | An approved implementation decision makes it necessary for verification (own kernel → independent oracle, IDR-10) | IDR-10 |

### 2.2 MVP-Should criteria

| ID | Criterion |
|---|---|
| IS-01 | RTM priority *Should*, release MVP, and no MVP-Core function needs it (soft dependencies are integrated through the op registry or optional UI panels — see §5) |
| IS-02 | Removing it leaves WF-MVP-01 complete and every *Must* requirement covered |

### 2.3 Exclusion criteria (Next version or Deferred)

| ID | Criterion | Applies to |
|---|---|---|
| EC-01 | Release post-MVP or research-only in RTM v0.3 / function catalogue | FN-PMV-01…12 |
| EC-02 | No approved requirement exists (GAP-M05/M06/M07/M15) | FN-PMV-11, FN-PMV-12 |
| EC-03 | Would change the measured surface or topology without a requirement (denoising, remeshing, reconstruction) | FN-PMV-12 |
| EC-04 | Prescribes, suggests or automates a clinical decision, or ships an unvalidated model (AI-01…AI-09; ADR-015) | FN-PMV-10 |
| EC-05 | Requirement decided *Won't (this release)* by the owner (DEC-011 shell; FR-163 shared review) | FN-PMV-06, FN-PMV-07 |
| EC-06 | Depends on an unresolved owner decision (OQ-AI-02 → DATA-18) | FN-CAS-09 |

## 3. MVP-Core (127 functions)

### 3.1 Functions by module

| Module | MVP-Core | MVP-Should | Next / Deferred |
|---|---|---|---|
| IAM | IAM-01, IAM-02, IAM-03, IAM-04, IAM-05 | IAM-06 | — |
| API | API-01, API-02 | — | — |
| AUD | AUD-01 … AUD-06 | — | — |
| CFG | CFG-01, CFG-02, CFG-04, CFG-05, CFG-06, CFG-07, CFG-08 | CFG-03 | — |
| JOB | JOB-01 … JOB-04 | — | — |
| BLB | BLB-01 … BLB-04 | — | — |
| CAS | CAS-01, CAS-02, CAS-03, CAS-04, CAS-06, CAS-07, CAS-08 | CAS-05 | CAS-09 (Deferred) |
| SCN | SCN-01 … SCN-07, SCN-11, SCN-12 | SCN-08, SCN-09, SCN-10 | — |
| KIO | KIO-01 … KIO-07 | — | — |
| KVL | KVL-01 … KVL-07 | — | — |
| KFR | KFR-01 … KFR-04 | — | — |
| KAN | KAN-01, KAN-02 | KAN-03 | — |
| KMS | KMS-01 … KMS-05 | KMS-06 | — |
| KOP | KOP-01, KOP-04, KOP-05, KOP-06, KOP-08, KOP-09, KOP-10, KOP-11, KOP-13 | KOP-02, KOP-03, KOP-07, KOP-12 | — |
| KCP | KCP-01, KCP-02, KCP-04 | KCP-03 | — |
| KRP | KRP-01 … KRP-04 | — | — |
| KEX | KEX-01, KEX-02 | — | — |
| ANA | ANA-01 … ANA-05 | — | — |
| MEA | MEA-01 … MEA-04 | — | — |
| DES | DES-01 … DES-06 | DES-07 | — |
| REV | REV-01, REV-02, REV-03, REV-04, REV-06 | REV-05 | — |
| EXP | EXP-01 … EXP-03 | — | — |
| RPT | — | RPT-01, RPT-02, RPT-03 | — |
| UIX | UIX-01 … UIX-05 | UIX-06 | — |
| OPS | OPS-01 … OPS-12 | — | — |
| PMV | — | — | PMV-01, -02, -03, -04, -05, -08, -09, -11 (Next); PMV-06, -07, -10, -12 (Deferred) |

Requirement IDs per function are in the WBS (`requirement_ids`) and in FUNCTION_REQUIREMENT_TRACEABILITY_v1.0.csv.

### 3.2 Should functions promoted to MVP-Core (IDR-35)

| Function | Requirement IDs | Reason (criterion) |
|---|---|---|
| FN-AUD-03 Verify audit chain | SEC-03; FR-121; SEC-14 | IC-04: tamper evidence is only meaningful if verified; the restore drill re-verifies the chain (TC-SEC-08) |
| FN-AUD-04 View and filter audit log | FR-122; NFR-08 | IC-02: dependency of FN-AUD-05 → FN-OPS-09 (Must; STK-07, VER-10, VER-23) |
| FN-AUD-05 Export audit log as CSV | FR-122; INT-07; SEC-15 | IC-02: pilot analytics (FN-OPS-09, Must) read the CSV |
| FN-BLB-03 Periodic blob re-verification | FR-011; SEC-08; SEC-14 | IC-02: the restore drill (FN-OPS-05, Must) re-verifies blob SHAs |
| FN-OPS-03 Dependency vulnerability scan | SEC-09 | IC-03: SD-04 makes CVSS ≥ 7.0 release-blocking — the gate needs the scan |
| FN-OPS-07 Geometry oracle tests (non-shipped) | VER-01; VER-08 | IC-05: own kernel algorithms are accepted only against independent oracles (IDR-10, GTS §3) |
| FN-DES-05 Out-of-range confirmation | SAF-07 | IC-04: safety control on technician-entered magnitudes |

### 3.3 Technical dependencies of the MVP (enablers without their own catalogue function)

| ID | Enabler | Needed by | Task |
|---|---|---|---|
| TDEP-01 | Ratified decision record (IDR-01…36) | 16 previously blocked tasks (closure, measurement definitions, approval binding, erasure, Supabase mapping) | XC-FND-01 |
| TDEP-02 | Monorepo, CI stages, standards tooling | Every task | XC-FND-02/03/04 |
| TDEP-03 | Database schemas, roles, migrations | All B/A/J/O tasks | XC-FND-05 |
| TDEP-04 | OpenAPI contract + generated TS client | All UI tasks | XC-FND-06 |
| TDEP-05 | Kernel contracts (MeshArrays, jude-arr/1, OpResult, runner) | All kernel tasks | XC-FND-12 |
| TDEP-06 | Exact predicates (orient2d/orient3d) | KVL-05, KVL-02, KIO-03, KMS-02/04, KOP-06 | XC-SHR-01 |
| TDEP-07 | Deterministic BVH | KVL-05, KAN-01, KAN-03, KCP-01, X-01 | XC-SHR-02 |
| TDEP-08 | Fixture sets T1–T15 | All geometric verification tasks | FN-OPS-06, XC-SHR-03 |
| TDEP-09 | Supabase wiring + IF-04 adapter, deployment topology, worker sandbox | Real data, backup, parsing | XC-FND-07/08/09 |
| TDEP-10 | Library lock-in evidence (X-01, X-02, X-06, X-08) | LOD, BVH/numba choice, SOUP freeze | XC-EXP-LOCK |
| TDEP-11 | VER-22 inspection record | Every real-scan task (BM-02, X-02R, X-03, X-05, pilot) | XC-PLT-01 |

## 4. MVP-Should (19 functions) and cut line

Ordered from **keep longest (1)** to **cut first (19)**. At RC1 (XC-REL-01) any unfinished item is moved to v1.1 starting from the bottom. Effort = most-likely ideal person-days of all tasks of the function.

| Rank | Function | Requirement IDs | Effort (ML pd) | Why this rank |
|---|---|---|---|---|
| 1 | FN-SCN-08 Plausible head-size warning | SAF-04 | 1.0 | Cheap protection against unit errors (×10) |
| 2 | FN-KOP-07 Uniform normal offset | FR-177; SAF-10 | 6.0 | Common positive-mould operation for technicians |
| 3 | FN-KCP-03 Point deviation query | FR-071 | 1.5 | Low cost, review usability |
| 4 | FN-KAN-03 Sector coverage analysis | FR-172 | 6.0 | Scan-coverage evidence for the frame step |
| 5 | FN-SCN-09 Record and lock scan metadata | DATA-01; FR-181 | 2.0 | Provenance for pilot analysis |
| 6 | FN-REV-05 Reject design version | FR-092; DATA-22 | 2.0 | Structured rejection reasons |
| 7 | FN-UIX-06 Number and time formatting | NFR-09; NFR-08 | 1.5 | Display precision consistency |
| 8 | FN-RPT-02 Render deviation image off-screen | FR-110 | 2.5 | Needed only by the PDF report |
| 9 | FN-RPT-01 Generate case report PDF | FR-110; FR-111; INT-06; UR-10 | 2.5 | Admin convenience; all data already in records |
| 10 | FN-RPT-03 Download report | SEC-15; SEC-16 | 2.0 | Follows RPT-01 |
| 11 | FN-KOP-12 Local windowed-sinc smoothing | FR-179 | 6.0 | DEC-028 local smoothing; workaround: clinic smooths in Artec Studio |
| 12 | FN-KOP-02 Fill selected holes | FR-021 | 14.0 | Most expensive Should; X-05 on real scans decides value |
| 13 | FN-KMS-06 Synthetic-surface contact flag | FR-021 | 1.5 | Only meaningful with FN-KOP-02 |
| 14 | FN-KOP-03 Decimate as recorded operation | FR-022; NFR-03 | 6.0 | Only needed if real scans exceed N (BM-02) |
| 15 | FN-CAS-05 Secondary-use permission per scan | DATA-14 | 2.0 | Needed only for dataset work (post-MVP AI) |
| 16 | FN-SCN-10 Tag scan outcome | DATA-17; DATA-22 | 2.0 | Analytics nicety |
| 17 | FN-IAM-06 Record quarterly account review | SEC-19 | 1.0 | Can be a manual procedure in the pilot |
| 18 | FN-CFG-03 Optional second-person config approval | FR-141 | 2.0 | Off by default (DEC-020) |
| 19 | FN-DES-07 Templates: save, apply, version | FR-060; FR-061; FR-062; UR-07 | 6.0 | Efficiency feature; not needed to prove the workflow |

Experiment XC-EXP-05 (X-05 hole filling on clinic scans) is MVP-Should together with FN-KOP-02.

## 5. Soft dependencies removed from the Core path (documented in the generator, `DROP_EDGES`)

| Edge in FUNCTION_CATALOG | Treatment |
|---|---|
| FN-KOP-04 → FN-KOP-03 | Display LOD uses the library decimator chosen by X-01 (IDR-12); recorded op cleanup.decimate stays Should |
| FN-SCN-11 → FN-KOP-02, FN-KOP-03 | SCN-11 manages the ops registered at runtime (FN-KRP-04); Should ops appear when merged |
| FN-MEA-01 → FN-KMS-06 | Flag field filled when FN-KMS-06 exists (only relevant once hole filling exists) |
| FN-REV-02 → FN-KCP-03 | Point query is an optional panel of the deviation view |
| FN-ANA-04 → FN-KAN-03 | Coverage step shown when FN-KAN-03 merges |
| FN-KIO-05 → FN-KIO-03/04 | Indexed-mesh builder accepts any parser output; OBJ/PLY parsers arrive in M2 |
| FN-OPS-07 → FN-KCP-04 | Oracle container needed in M1 for X-02; KCP-04 comparisons added in M2 |

## 6. Next version (v1.1) — not scheduled, outline effort only

| Function | Requirement IDs | Reason for deferral | Outline effort (ML pd) |
|---|---|---|---|
| FN-PMV-01 Follow-up encounters and multi-device episodes | FR-150; FR-154; FR-155; DATA-12; UR-11 | Post-MVP (CF-09 decision 13) | 15 |
| FN-PMV-02 Scan-to-scan registration and overlays | FR-151; FR-176; SAF-12 | Post-MVP, Could | 15 |
| FN-PMV-03 Trend table, definition warning, repeatability band | FR-152; FR-153; VER-05 | Needs PMV-01 and VER-05 study | 15 |
| FN-PMV-04 Mirrored reference overlay | FR-160 | Post-MVP, Could | 15 |
| FN-PMV-05 Trim/marking curve and clearance checklist | FR-161 | Post-MVP, Could; trim happens in production | 15 |
| FN-PMV-08 Protected regions | FR-174 | Post-MVP, Could | 15 |
| FN-PMV-09 Dataset snapshot export | DATA-20 | Needs DATA-14 + privacy rules | 15 |
| FN-PMV-11 3MF export | — (GAP-M15) | No approved requirement | 15 |

Outline total ≈ 120 ML pd (range 64–200), **not** included in MVP totals; to be re-estimated in the v1.1 planning cycle.

## 7. Deferred / research-only

| Function | Requirement IDs | Reason |
|---|---|---|
| FN-PMV-06 Helmet shell generation and wall thickness | FR-162 | Won't (DEC-011: positive-mould STL only; clinic thermoforms) |
| FN-PMV-07 Read-only shared review | FR-163 | Won't (needs privacy rules) |
| FN-PMV-10 AI suggestion framework | AI-01…AI-09; DATA-21 | Research-only; ADR-015; no unvalidated model in MVP |
| FN-PMV-12 Denoising, reconstruction, remeshing | — (GAP-M05/M06) | No requirement; would change measured surface/topology; Artec Studio does pre-processing (ODC-04) |
| FN-CAS-09 Cohort descriptors | DATA-18 | Unresolved owner decision OQ-AI-02 (EC-06) |

## 8. Scope changes that require a documentation update (XC-FND-10)

| Change | Document | Decision |
|---|---|---|
| Promote FN-AUD-03/04/05, FN-BLB-03, FN-OPS-03, FN-OPS-07, FN-DES-05 to Core | RTM v0.4 status note (requirement priority unchanged; implementation priority raised) | IDR-35 |
| Add FR for case list/search and for synthetic-surface warning | RTM v0.4 new rows | IDR-28 |
| Correct BL-017 wording (closure = pinned terminal op) and BL-030/BL-115 (DEC-020) | Backlog v0.4 | IDR-01, IDR-32 |
| Retire BL-112 | Backlog v0.4 | IDR-32 |
