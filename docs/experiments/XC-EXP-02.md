# XC-EXP-02 — X-02 self-intersection detector vs CGAL (synthetic part)

| Field | Value |
|---|---|
| Task | XC-EXP-02 (X-02): evidence for TD-05 and TQ-22 |
| Requirements | FR-171, VER-08 |
| Date | 2026-12-04 |
| Scope | The shipped detector FN-KVL-05 (main at ab5d569 + this harness), Python 3.12, linux/amd64. Synthetic inputs only; the real-scan part is XC-EXP-02R (after VER-22). |
| Status | **Accepted.** The engineering lead signed on 2026-12-04 (§7). |

## 1. Question

TD-05 proposes the kernel's own self-intersection detector (ALG-11: BVH broad phase, exact predicates, a rational fallback), with CGAL kept as the CI oracle. It names one open risk: "performance on ghost layers unknown (X-02)". TD-05 says a commercial CGAL licence is needed only if X-02 fails.

This report asks four things:
1. Does the detector count the same pairs as CGAL on the VER-08 defect fixtures and on ghost layers?
2. How does its time grow with the face count m?
3. Is the incremental mode (FN-KVL-05.4) exact?
4. What does a local edit cost? (TQ-22: the incremental time budget per op.)

## 2. Method

The harness is in `infra/experiments/x02/`.

- **Image (`Dockerfile`):**
  - Base: `python:3.12.16-slim-bookworm` and `uv 0.10.6`, pinned by digest.
  - Dependencies: the kernel's locked closure plus the locked `oracle` group, exported from `uv.lock` and installed hash-checked and binary only. **CGAL is GPL and oracle-only (IDR-16):** it is in this experiment image and the nightly oracle stage, never in a shipped image.
  - Determinism regime TD-19, with the numba cache filled at build time. Runs as user 10001 with a read-only root and `--network none`.
- **Oracle:** CGAL Polygon Mesh Processing `self_intersections` on a `Polyhedron_3` (Epick kernel: exact predicates). It is the same call as the oracle test of TSK-OPS-07-C.
  - `Polyhedron_3` holds only manifold, consistently oriented meshes. Where it drops faces, the case is reported as **"oracle cannot hold"**, never compared.
- **Inputs (synthetic only, SEC-17):**
  - the 11 T3 defect fixtures;
  - clean phantoms: icosphere R 75 at s3–s5, a rotated ellipsoid, a torus;
  - **ghost layers** around an s3 outer shell:
    - inner shells inset by 1.5, 0.5, 0.1, 10⁻³ and 10⁻⁶ mm;
    - an inner shell moved sideways by 1.0 / 1.6 / 3.0 / 10 mm (1.0 stays inside; the others cross);
    - an inner shell with every coordinate **one ulp** towards zero;
    - an **exact duplicate** shell (coincident faces, distinct vertices);
  - **folds:** one vertex of an s3 sphere pushed through the opposite side (4 vertices).
- **Series**, each case in a fresh process:
  - **agree:** our count against CGAL's;
  - **time:** median and p95 of 10 calls after one warm-up call, for both detectors. The single shell runs s3–s7; the ghost pair (gap 0.5 mm) runs s3–s6. CGAL's time is the `self_intersections` call on an already built `Polyhedron_3`; the build time is reported separately.
  - **incremental:** a 15 mm patch at the anterior pole is edited twice:
    - "bump": moved 0.5 mm outward, which creates no intersection;
    - "fold": one vertex pushed through.

    The full check and the incremental check (`faces` = the edited faces) are both timed, and their results are compared exactly.

## 3. Host

CI, workflow `x02-self-intersection`, run 47285092517.

| | |
|---|---|
| CPU | Intel Xeon 6975P-C (4 vCPU visible) |
| Memory | 15.3 GiB |
| OS | Ubuntu 24.04.5 LTS, kernel 7.0.0-1018-aws |
| Image | `sha256:45e431a3a9fbd7f4f916f483a079443db2fb7f47bc7ea6003a718599efa09bc4` |
| Python / libraries | 3.12.16; numpy 2.5.4, numba 0.68.1, llvmlite 0.50.0, CGAL bindings 6.0.1.post202410241521 |
| Runs | 44 cases, 10 timed calls per timed case, 0 errors |

The raw data is in `docs/experiments/XC-EXP-02/ci/`: `series.jsonl`, `agreement.csv`, `timing.csv`, `incremental.csv`, `summary.json` and `env.json`.

## 4. Results

### 4.1 Agreement with CGAL: 27 of 27 compared cases equal

| Group | Cases | Our pairs = CGAL's |
|---|---|---|
| T3 defects | self_intersection 18, ghost_layer 0, ghost_layer_crossing 78, duplicate_vertices 25, extra_component 0, hole_one_ring 0, degenerate_faces 0 | 7/7 |
| Clean phantoms | sphere s3, s4, s5; ellipsoid; torus: all 0 | 5/5 |
| Ghost gaps | 1.5, 0.5, 0.1, 10⁻³, 10⁻⁶ mm: all 0 | 5/5 |
| Ghost shifts | 1.0 → 0; 1.6 → 74; 3.0 → 174; 10 → 194 | 4/4 |
| One-ulp shell | 0 | 1/1 |
| Exact duplicate shell | 4 100 | 1/1 |
| Folds | 10, 10, 18, 12 | 4/4 |

**Not compared** (the oracle cannot hold them; the reason is checked, not assumed): duplicate_faces, flipped_faces, nonmanifold_edge and nonmanifold_vertex. On these the detector reports 5, 0, 0 and 0, as the T3 truth and the KVL-07 table expect. The nightly oracle stage keeps the same exclusions.

The hardest cases for exactness agree: a shell 10⁻⁶ mm inside another, a shell one ulp away (no pair), and an exactly coincident copy (4 100 pairs, all coplanar).

### 4.2 Time against m

| Case | Faces | Pairs | Candidate pairs | Ours median / p95 (s) | CGAL median / p95 (s) | CGAL build (s) |
|---|---|---|---|---|---|---|
| sphere s3 | 1 280 | 0 | 7 866 | 0.0031 / 0.0032 | 0.0016 / 0.0017 | 0.024 |
| sphere s4 | 5 120 | 0 | 31 194 | 0.0124 / 0.0128 | 0.0052 / 0.0053 | 0.032 |
| sphere s5 | 20 480 | 0 | 124 218 | 0.053 / 0.053 | 0.021 / 0.021 | 0.098 |
| sphere s6 | 81 920 | 0 | 495 666 | 0.236 / 0.238 | 0.088 / 0.090 | 0.277 |
| **sphere s7** | **327 680** | 0 | 1 979 826 | **1.087 / 1.098** | **0.493 / 0.503** | 1.125 |
| ghost pair s3, gap 0.5 | 2 560 | 0 | 24 464 | 0.0127 / 0.0130 | 0.0038 / 0.0039 | 0.027 |
| ghost pair s4 | 10 240 | 0 | 93 188 | 0.039 / 0.039 | 0.014 / 0.015 | 0.045 |
| ghost pair s5 | 40 960 | 0 | 352 652 | 0.157 / 0.159 | 0.062 / 0.063 | 0.150 |
| **ghost pair s6** | **163 840** | 0 | 1 319 936 | **0.662 / 0.668** | **0.277 / 0.280** | 0.537 |

The fitted exponent α in time ∝ m^α:

| Detector | Single shell | Ghost pair |
|---|---|---|
| Ours | 1.06 | 0.96 |
| CGAL | 1.03 | 1.04 |

- **Both detectors are linear in m**, ghost layers included: a ghost layer adds candidate pairs in proportion to its faces (about 6 per face here), not quadratically.
- **Ours is 2.2–3.3× slower than CGAL's detection call.** Counting CGAL's mesh construction, which our call includes (it builds its own BVH), ours is faster from s6 up: 1.09 s against 1.62 s at s7.

### 4.3 Incremental mode: exact, and about 3× faster

| Mesh | Edited faces | Edit | Full count | Incremental count | Equal on edited faces | Full (s) | Incremental (s) | Speed-up |
|---|---|---|---|---|---|---|---|---|
| sphere s4 | 66 | bump | 0 | 0 | yes | 0.0125 | 0.0033 | 3.8× |
| sphere s4 | 66 | fold | 18 | 18 | yes | 0.0130 | 0.0037 | 3.6× |
| sphere s5 | 244 | bump / fold | 0 / 18 | 0 / 18 | yes | 0.054 | 0.016 | 3.5× |
| sphere s6 | 892 | bump / fold | 0 / 18 | 0 / 18 | yes | 0.240 | 0.077 | 3.1× |
| sphere s7 | 3 380 | bump / fold | 0 / 18 | 0 / 18 | yes | 1.11 | 0.39 | 2.9× |

The incremental result equals the full result restricted to the edited faces, exactly, in every case.

The speed-up falls as m grows because **the incremental call still builds the BVH of the whole mesh**. That build is linear in m, while the pairs it then tests depend only on the patch. At 327 680 faces, 0.39 s of a local re-check is almost all tree construction.

## 5. Findings

1. **The detector is correct against the oracle**: 27 of 27 comparable cases agree exactly. The 4 cases CGAL cannot represent are excluded for a checked reason. Exact predicates hold where floating-point tests would fail: a 10⁻⁶ mm gap, a one-ulp offset, and coincident shells.
2. **Ghost layers are not a performance problem on synthetic shells.** Time stays linear (α 0.96–1.06), so the TD-05 risk "performance on ghost layers unknown" does not materialise here. Pathological real overlaps need real scans: the X-02R part, after VER-22.
3. **Ours is 2–3× slower than CGAL's detection call, but not slower end to end.** It builds its own tree in the same call, and it stays within the BM-01 integrity numbers (self-intersection ≈ 6.4 s at 1.3 M faces).
4. **The incremental mode is exact but only about 3× faster**, because it rebuilds the BVH of the whole mesh on every call. For TQ-22 (a per-op budget during interactive editing), the cost of a local re-check should depend on the edit, not on m.
5. **No call reached the work budget**: candidate pairs are about 6 per face. `max_pairs` therefore only bounds pathological inputs; its value stays a deployment setting (TQ-22, NFR-04).

## 6. Recommendation (proposed)

1. **TD-05: keep the own detector (ALG-11) as decided, and keep CGAL as the CI oracle only.** X-02 did not fail, so no commercial CGAL licence is needed (TD-05's condition). This is evidence for XC-EXP-LOCK.
2. **TQ-22: do not set the incremental budget from these numbers yet.** First let the incremental check reuse the design's BVH across edits, refitting the moved faces (the BVH supports `refit`), instead of rebuilding it. Then measure a local re-check again (expected: proportional to the edit). This is a follow-up to propose for FN-KOP-13 (M4), not part of this task.
3. **Re-run X-02** with the real-scan part (XC-EXP-02R, after VER-22) and whenever FN-KVL-05 changes. Compare the counts and the α values with this baseline.

## 7. Sign-off

| Role | Name | Date | Decision |
|---|---|---|---|
| Engineering lead | Ayau | 2026-12-04 | ☑ Accept §6 ☐ Accept with changes ☐ Reject |

**Form of approval:** an answer in the implementation session on 2026-12-04 ("Accept §6"), given after the results and this report were presented.

**Effect:**
- TD-05 keeps the own detector (ALG-11) as decided, with CGAL as the CI oracle only. This is evidence for XC-EXP-LOCK.
- TQ-22 stays open until the incremental check reuses the BVH (follow-up for FN-KOP-13).
- The real-scan part is XC-EXP-02R.

## 8. Reproduce

- **CI:** run the workflow `x02-self-intersection`, by dispatch (input `runs`) or with any PR that touches `infra/experiments/x02/**`. Its artifact `x02-ci` holds the same files as `ci/`.
- **Local (needs Docker):**
  1. `docker build --platform linux/amd64 -f infra/experiments/x02/Dockerfile -t jude-x02:exp .`
  2. `bash infra/experiments/x02/run.sh jude-x02:exp <out_dir> 10`
