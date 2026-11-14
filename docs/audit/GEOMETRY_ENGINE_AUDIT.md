# Geometry Engine Audit

> Audit date: 2026-11-06 · Scope: `backend/app/services/{mesh_loader,head_frame,head_metrics,asymmetry,geodesic_curve,local_smoothing,units,zones,versioning}.py`, `services/geometry/*`, `frontend/features/viewer/ModelViewer.tsx`
> No geometry algorithm was modified during this audit.
> Environment: trimesh 4.12.2, pygeodesic (installed in `backend/.venv`), Python 3.12.

## Summary

The analytic core is sound and well tested in isolation: an orthonormal right-handed head frame, robust contour handling, and a resolution-invariant zone model. The **integration** around it is not:

- **Coordinates:** points from the viewer arrive in a different frame (GEO-01).
- **Geodesic curves:** multi-point curves are stitched backwards (GEO-02).
- **Asymmetry heatmap:** values cannot be mapped onto the displayed mesh (GEO-03).
- **Versioning:** versions are never used as geometry inputs (GEO-04).
- **Units:** the pipeline is unreachable (GEO-05).
- **Preview:** generation is broken (GEO-06).

PO decisions Q5, Q6 and Q8 add requirement gaps in validation, unit handling and correction.

## Operation inventory and complexity

| Operation | Code | Complexity (N vertices, F faces) | Notes |
|---|---|---|---|
| Load mesh | `mesh_loader.load_mesh` → `trimesh.load(force="mesh")` | O(F) + merge | `process=True` default → **vertices merged/reordered** |
| Validate | `geometry/validator.validate_mesh` | O(F) + `split()` O(F) | watertight, winding, components, faces ≥1000, extent 50–5000 |
| Preview | `geometry/preview.create_preview_mesh` | quadric decimation | **fails without `fast_simplification`** |
| Head frame | `head_frame.build_head_frame` | O(1) | Gram–Schmidt; collinearity guards (1e-6) |
| Slice search | `head_metrics.best_slice_height` | O(K·F), K=(z_max−z_min)/step (21 by default) | each level runs a full `mesh.section` |
| CI / diagonals | `cephalic_index`, `diagonals` | O(contour) | Shapely polygon, `buffer(0)` repair, centroid centre |
| Asymmetry | `asymmetry.asymmetry_map` | O(N log F) (`nearest.on_surface`, rtree) | returns N floats in JSON |
| Geodesic path | `geodesic_curve.compute_geodesic_path` | exact MMP; build cost per call; ~0.8 s @ 10k verts per blockers.md | **re-built for every segment** |
| Smoothing weights | `local_smoothing.compute_falloff_weights_optimized` | O(N) prefilter + exact geodesic on submesh | 1.5·r Euclidean prefilter is safe (geodesic ≥ Euclidean) |
| Laplacian | `apply_local_laplacian_smoothing` | O(N·iter) Python loop | loops over all vertices, skips zero weights |
| Zones mask | `zones.zone_mask` | O(N) vectorised | resolution-invariant by design |

---

### GEO-01 — Viewer and backend use different coordinate frames
**Severity:** Critical · **Status:** CONFIRMED-CODE
- **Location:**
  - `frontend/features/viewer/ModelViewer.tsx:135-142`: `object.position -= bbox.center`
  - `ModelViewer.tsx:200-210`: emits `hits[0].point`, which is in world space
  - consumers: `features/helmet/HeadLandmarksTool.tsx:315-321`, `features/trim-lines/TrimLineDrawer.tsx:124-128`, `features/viewer/SmoothingTool.tsx:83-92`
  - backend: `api/geometry.py` loads the raw file through `load_mesh_from_url`
- **Evidence:** A repository-wide search finds no `worldToLocal`, `localToWorld` or `matrixWorld` inverse anywhere in the frontend. The backend never applies an offset.
- **Actual:** Every point sent by the UI equals `p_file − c`, where `c` is the file bbox centre.
  - `build_head_frame` produces `origin' = origin − c`.
  - `to_head_frame(v, origin', R)` therefore shifts the whole head by `R·c`.
  - Slice heights (the z offset), the mid-sagittal mirror plane `x = 0`, and nearest-vertex snapping for trim and smoothing are all displaced by up to |c|.
  - For scanners that export in device coordinates, |c| can be hundreds of millimetres.
- **Expected:** All persisted coordinates are in the file (scan) frame, or in a documented canonical frame, together with their units.
- **Impact:** CI, CVAI, asymmetry and zones are **wrong, silently**, for any scan whose bbox centre is not at the origin. The landmark-based workflow fails or is meaningless. The synthetic test heads are centred at the origin, which hides the defect (TEST-07).
- **Recommendation:**
  1. Convert hits with `mesh.worldToLocal(point.clone())` (or keep the mesh at the origin and move the camera instead).
  2. Store `coordinate_frame: "file"` and `units` alongside each landmark set.
  3. Add a regression test with a scan translated by (+120, −40, +300) mm; metrics must equal those of the centred scan within tolerance.
  4. Re-validate any landmarks already stored (ASSUMPTION: production data may be affected).
- **Dependencies:** GEO-05 (units), CLIN-02 (provenance).
- **Regression risk:** High for existing stored landmarks, which need a migration or recapture; low for code.

### GEO-02 — Multi-point geodesic curves are stitched in reverse
**Severity:** Critical · **Status:** CONFIRMED-EXEC
- **Location:** `services/geodesic_curve.py:6-32`
- **Evidence (executed, read-only):**
  ```text
  pygeodesic geodesicDistance(0, 100): path[0] == vertex[100] (target), path[-1] == vertex[0] (source)
  compute_geodesic_curve_through_points(icosphere r=80 mm, [0,100,300]):
    n=59 points · max step 141.25 mm · median step 6.04 mm
    starts at anchor 0? False · starts at anchor 1? True · ends at anchor 2? False
  ```
- **Actual:** Each segment arrives target→source. Concatenation drops `segment[1:]`, the wrong endpoint. The curve therefore runs v1→v0, jumps about 141 mm, runs v2→v1, and so on. Even a 2-point curve comes back reversed.
- **Expected:** A continuous polyline from anchor 0 to anchor n in order, with no jump larger than about one edge length.
- **Impact:** Trim lines (ear cutouts, forehead, lower edge) are geometrically wrong, and any shell or export built on them would be wrong too.
- **Recommendation:** Reverse each returned path (`path[::-1]`) before stitching. Then add tests asserting `curve[0]≈anchor0`, `curve[-1]≈anchor_n` and max step ≤ k·mean edge length (TEST-03).
- **Dependencies:** GEO-01 (anchor coordinates), GEO-09 (performance).
- **Regression risk:** Low. Any stored `trim_lines.geometry_data.curve_points` should be regenerated.

### GEO-03 — Asymmetry-map vertex order does not match the viewer mesh
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `services/mesh_loader.py:48` (`trimesh.load(..., force="mesh")`, `process=True` by default), `services/asymmetry.py:78-85`, `frontend/features/helmet/AsymmetryOverlay.tsx:219-227`
- **Evidence:**
  - trimesh merges duplicate vertices and drops unreferenced ones, giving roughly F/2 vertices for a closed mesh.
  - Three's `STLLoader` returns non-indexed geometry with 3·F positions.
  - The overlay compares lengths and bails out with «Модель была изменена, пересчитайте.».
- **Actual:** The heatmap never renders for STL, the dominant format. For PLY/OBJ, parity holds only if the file has no duplicate or unreferenced vertices.
- **Expected:** A deterministic mapping from per-vertex values to displayed vertices.
- **Impact:** The heatmap view of step 3 is unusable.
- **Recommendation:** Pick one of these:
  - load with `process=False` and send values per original index;
  - send per-face values;
  - return a binary array plus an index map;
  - render a backend-produced coloured mesh.

  Then test with a real STL round-trip.
- **Dependencies:** GEO-01, SEC-08 (payload size).
- **Regression risk:** Medium. `process=False` changes the inputs of other algorithms; scope the change to the asymmetry path or re-verify all of them.

### GEO-04 — Versions are recorded but never used as geometry inputs
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `services/mesh_loader.py:85-107` (`load_mesh_from_url(scan_id)` → `scans.file_url`); every endpoint in `api/geometry.py` (`:83, :167, :282, :397, :457, :517`); `services/versioning.py:31-121`
- **Evidence:** `apply-smoothing` and `convert-units` accept a `version_id`/`parent_version_id`, but load the **scan's original file**. The result is saved with that parent ID.
- **Actual:**
  - Successive corrections don't accumulate: each one restarts from the raw scan.
  - The converted-to-mm version is never analysed.
  - Metrics, asymmetry and geodesics always use the raw file.
  - The version graph claims a lineage that doesn't match the content.
- **Expected (PO Q6, Q7):** The mm-converted mesh is the canonical working model and the first derived version. History is linear; every operation applies to the current head version; the original scan is immutable.
- **Impact:** Correction and units workflows can't produce valid results, and the reproducibility claims fail.
- **Recommendation:** Add `load_version_mesh(version_id)`. Geometry endpoints take `version_id` (not `scan_id`) and verify it belongs to the caller's project and clinic. Store a mesh hash per version.
- **Dependencies:** BL-04 (initial version creation), DB-13 (per-version snapshots), SEC-01.
- **Regression risk:** Medium.

### GEO-05 — Units pipeline is unreachable and internally inconsistent
**Severity:** High · **Status:** CONFIRMED-CODE
- **Location:** `services/geometry/validator.py:10-12,70-77`; `core/clinical_defaults.py:71-78`; `services/units.py:94-154,194-216`; `api/geometry.py:445-550`
- **Evidence:**
  - **Validator vs units:** the validator marks max extent < 50 mm as `INVALID_SCALE`. A head scan in metres (~0.18) or centimetres (~18) is therefore marked **invalid** at upload, before `detect-units` could run. `detect-units` then still analyses it.
  - **Two plausibility ranges:** 50–5000 mm (validator constants, kept outside clinical_defaults) and 70–220 mm (`SCAN_BBOX_*`).
  - **Ambiguous detection:** extents of 30–70 raw units classify as `mm` while `plausible_in_mm=False`; no "ambiguous" state is returned.
  - **Landmarks:** `convert_landmarks_to_mm` and `detect_and_convert` are never called by the API, so stored landmarks are never rescaled.
  - **Metrics:** run on the raw file, so a metre-scale scan sliced at z∈[20,60] fails with «Сечение пусто».
  - **Not wired:** no UI calls detect or convert (BL-02/BL-04).
- **Expected (PO Q6):** Auto-detect by extents, one-click confirmation (mandatory when ambiguous), original immutable, mm mesh as the canonical working version.
- **Impact:** Any non-mm scan is rejected or mis-analysed.
- **Recommendation:**
  1. Run units detection before scale validation, and have validation judge the *converted* extents.
  2. Keep one plausibility range, in clinical_defaults.
  3. Return `ambiguous: bool`.
  4. Create the mm version automatically after confirmation and convert landmarks with it.
- **Dependencies:** GEO-04, DB-03 (`author_type`), BL-05.
- **Regression risk:** Medium.

### GEO-06 — Preview generation always fails above 50k faces
**Severity:** High · **Status:** CONFIRMED-EXEC
- **Location:** `services/geometry/preview.py:29-38`; `backend/requirements.txt`
- **Evidence (executed):** `create_preview_mesh(<icosphere 81 920 faces>)` printed `No module named 'fast_simplification'` and returned `None`.
- **Actual:**
  - Above 50k faces: no preview is ever produced, and the error is swallowed with `print`.
  - At or below 50k faces: the function returns the **original** mesh as the "preview", so `api/scans.py` writes `preview_mesh_url`/`preview_face_count`. Those columns don't exist in the migrations, so the scan stays `pending` (DB-01).
- **Expected:** A decimated preview for large meshes, and no preview at all for small ones.
- **Impact:** Large scans have no lightweight view (FE-04); small scans can get stuck in `pending`.
- **Recommendation:** Add the dependency, return `None` when no decimation is needed, log failures, and test both branches.
- **Dependencies:** BE-02, DB-01.
- **Regression risk:** Low.

### GEO-07 — Validation rules contradict scan reality and miss inside-out meshes
**Severity:** High (escalated after PO Q5) · **Status:** CONFIRMED-CODE
- **Location:** `services/geometry/validator.py:54-58`; `services/asymmetry.py:80-83`
- **Evidence:**
  - `NOT_WATERTIGHT` is a hard error.
  - `is_winding_consistent` passes a consistently **inward**-wound mesh.
  - The asymmetry sign is `sign((v − closest)·n_vertex)`, which assumes outward normals.
- **Expected (PO Q5):** Open-neck scans are normal. Small holes are auto-filled and the change shown to the user. Watertight is required only for exported files. Inside-out meshes are detected (signed volume < 0) and fixed or rejected.
- **Impact:** Normal clinical scans are rejected, and inverted meshes silently produce asymmetry maps with the opposite sign.
- **Recommendation:**
  - Classify boundary loops: the largest loop near the head-frame bottom counts as the neck opening, which is OK; small loops are holes, auto-filled with a report.
  - Check `mesh.volume > 0` after fill, or orient with `fix_normals`.
  - Make `cross_section` closure checks tolerant below the neck.
  - Add tests with open-neck fixtures.
- **Dependencies:** clinical sign-off on what counts as a "small hole" (threshold in clinical_defaults).
- **Regression risk:** Medium.

### GEO-08 — Correction operation does not match the specified semantics
**Severity:** High (escalated after PO Q8) · **Status:** CONFIRMED-CODE
- **Location:** `services/local_smoothing.py:216-270`; `api/geometry.py:122-218`; `core/clinical_defaults.py:33-36`
- **Evidence:**
  - Uniform Laplacian smoothing only moves vertices towards their neighbour average, which shrinks or flattens. There is no signed offset, no direction parameter and no magnitude in mm.
  - `intensity` is unvalidated; values > 1 or < 0 overshoot.
  - Each run is a Python loop over N vertices per iteration.
  - No preview endpoint and no self-intersection check.
  - README and docstrings claim "add/remove volume".
- **Expected (PO Q8):**
  - The operation acts on the head positive: `+` outward along the normal, `−` inward, with a normal or to-target direction mode.
  - Geodesic falloff.
  - Preview first; applying creates a version.
  - Default limits of ≤ 10 mm added and ≤ 5 mm removed per operation, stored in `clinical_defaults.py` [КЛИНИКА].
  - A self-intersection validator after every operation.
- **Impact:** Step 4 (correction) can't be built on the current operation.
- **Recommendation:**
  - Implement `offset_region(mesh, center, radius, delta_mm, direction, falloff)` using the existing geodesic weights (`compute_falloff_weights_optimized` is reusable).
  - Keep Laplacian as an optional "smooth" tool.
  - Add the limits and a self-intersection check (for example via `trimesh.collision` or a BVH triangle-triangle test on the affected region).
- **Dependencies:** GEO-04, CLIN-05, clinic sign-off on the limits.
- **Regression risk:** Low (new operation; the existing tests stay).

### GEO-09 — Concurrency and performance of geometry endpoints
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `api/geometry.py:61,132,232,348` (`async def`), `:91-99` (executor plus `wait_for`), `services/geodesic_curve.py:13`; `core/config.py:24` and `api/geometry.py:50` (duplicated `GEODESIC_TIMEOUT_SEC`)
- **Evidence:**
  - **Blocking:** `asymmetry-map`, `head-metrics` and `apply-smoothing` do CPU work and synchronous HTTP inside `async def`, which blocks the event loop.
  - **Timeout:** `asyncio.wait_for` cancels the awaiting coroutine but not the thread running pygeodesic, so the work continues.
  - **Re-initialisation:** `PyGeodesicAlgorithmExact` is rebuilt for each segment.
  - **Deprecated call:** `asyncio.get_event_loop()` inside a coroutine.
- **Impact:** One heavy request stalls all users. Timeouts accumulate busy threads in the default pool.
- **Recommendation:**
  - Make handlers `def` (FastAPI runs them in its thread pool), or offload to a process pool or worker.
  - Build the geodesic algorithm once per request.
  - Bound the input size.
  - Move the timeout into `Settings`.
- **Dependencies:** BE-05, SEC-08.
- **Regression risk:** Low.

### GEO-10 — Zones silently fall back to an identity frame
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `services/zones.py:82-86, 426-459`; `api/projects.py:98-109`
- **Evidence:** If the project's scan has no landmarks, `frame` stays `None`. `default_zones` then stores `frame = {origin:[0,0,0], R:I}`, so zones are persisted in raw scan coordinates and labelled anatomically. `ValidationError` (`core/exceptions`) is not mapped, so the client gets a 500.
- **Expected:** Creating zones requires landmarks (HTTP 422 otherwise). Zones belong to a version's landmark snapshot (PO Q7).
- **Impact:** Mislabelled zones, once the UI uses them.
- **Recommendation:** Raise a domain error when landmarks are missing, map it to 422, and link zones to version and landmark set.
- **Dependencies:** DB-13, BE-01.
- **Regression risk:** Low.

### GEO-11 — Reproducibility gaps
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Location:** `backend/requirements.txt`; `api/head_measurements.py:96-119`; `services/versioning.py:79-111`
- **Evidence:** Dependencies are unpinned. Measurements store no mesh hash, version ID, landmark snapshot or library versions. Versions store no hash.
- **Expected:** Any stored number can be recomputed bit-for-bit, or within a documented tolerance.
- **Recommendation:**
  - Pin dependencies (BE-02).
  - Add `mesh_sha256` to versions.
  - Record measurement provenance: `version_id`, `landmarks`, `params`, `algorithm_version`, `lib_versions` (CLIN-02).
- **Dependencies:** BE-02, CLIN-02.
- **Regression risk:** None.

### GEO-12 — Loader and viewer edge cases
**Severity:** Low · **Status:** CONFIRMED-CODE
- **Evidence:**
  - `preview.py:17-25` concatenates `Scene` geometries without applying node transforms, which misplaces multi-part OBJs.
  - `ModelViewer.tsx:236-243` uses only the first child mesh of an OBJ group for raycast and colours.
  - The viewer does not dispose the main mesh's geometry or material (`:279-304`).
  - `download_scan_file_to_tempfile` derives the extension from the URL (`:78`), so a URL with a query string breaks format detection.
- **Recommendation:** Use `scene.dump(concatenate=True)` (applies transforms); merge OBJ children; dispose resources; take the format from `scans.file_format`.
- **Regression risk:** Low.

### GEO-13 — Minor numerical and semantic notes
**Severity:** Low · **Status:** CONFIRMED-CODE
- The asymmetry docstring (`asymmetry.py:8-12`) says positive means "left side bigger than right". The code actually measures outward deviation from the mirrored surface on **either** side. The documentation should be fixed.
- Anchor snapping goes to the nearest vertex (`geodesic_curve.py:35-39`), so trim fidelity is limited by edge length. This is acceptable, and tested (`test_raycast_accuracy.py`).
- `_ray_boundary_intersection` takes the nearest boundary hit. On concave contours (for example an occipital notch) a diagonal could end early. No test covers this case.
- The head-frame tolerances (1e-6) are absolute, regardless of units: fine in mm, too strict in metres (GEO-05).

## Numerical stability and units — checklist

| Concern | State |
|---|---|
| Orthonormality of head frame | ✅ tested (`test_head_frame.py`) |
| Degenerate landmarks | ✅ ValueError on coincident/collinear |
| Units assumed mm | ⚠️ implicit everywhere; no check before metrics (GEO-05) |
| Contour closure | ✅ explicit errors; ⚠️ open-neck handling (GEO-07) |
| Polygon validity | ✅ `buffer(0)` repair |
| Normal orientation | ❌ not verified (GEO-07) |
| Determinism | ⚠️ deterministic given same deps; deps unpinned (GEO-11) |
| Coordinate frame of inputs | ❌ mismatch (GEO-01) |
