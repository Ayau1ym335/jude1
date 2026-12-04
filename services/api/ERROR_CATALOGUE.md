# Error catalogue `error/1`

This document describes the error catalogue of the API: which codes exist, which HTTP status each refusal returns, and how the catalogue is kept complete and stable (TSK-API-02-A; FN-API-02, IDR-05, TD-22, DS-24).

- **Catalogue:** [`src/jude_api/platform/error_catalogue.json`](src/jude_api/platform/error_catalogue.json).
- **Russian messages:** [`src/jude_api/platform/messages_ru.json`](src/jude_api/platform/messages_ru.json) (NFR-05).
- **CI check:** [`tools/contract/error_catalogue.py`](../../tools/contract/error_catalogue.py), run in the `contract` stage.

## Status

**Frozen 2026-11-25.** The engineering lead (the repository owner, Ayau1ym335) signed the catalogue off at the M0 exit, as IDR-05 requires. The sign-off covers:

- the HTTP statuses assigned by rule (R1, R2 below);
- the platform codes;
- the Russian messages.

`status` in `error_catalogue.json` now reads `frozen 2026-11-25 (…)`. From here on, the CI check also enforces stability against the base commit:
- no code is removed or renamed;
- no `http_status` or `kind` changes.

A new meaning gets a new code, and adding codes stays possible. A Russian message may still be reworded, because it is not part of a code's identity.

At the freeze the catalogue held 107 codes; the decisions recorded below are part of what was signed off.

## Contents: 108 codes

The codes come from two sources, plus platform codes and codes added by later tasks:

- **Every code used by any function of FUNCTION_TECHNICAL_SPECIFICATIONS_v1.0.** That is 95 codes, the completion criterion of the task.
- **Every code named by RTM v0.3 and v0.4** (IDR-05: RTM v0.3 names win). This adds `ZONE_CONTOUR_INVALID` (FR-183, RTM v0.4). The retired CN-11 names do not occur in the repository.
- **Six platform codes:**
  - `INTERNAL` (FN-API-02);
  - `NOT_FOUND`, `METHOD_NOT_ALLOWED`, `REQUEST_INVALID`, introduced by XC-FND-11 for framework errors;
  - `IDEMPOTENCY_KEY_REUSED` and `IF_MATCH_REQUIRED`, introduced by TSK-API-01-A (see the decisions below).
- **Three job-result codes** of TSK-JOB-02-J: `JOB_HANDLER_ERROR`, `JOB_LEASE_EXPIRED`, `JOB_TYPE_UNKNOWN`.
- **Two codes of kernel tasks:** `EXTENSION_MISMATCH` (warning, TSK-KIO-01-K) and `TRANSFORM_NOT_RIGID` (kernel, TSK-KFR-03-K).
- **One code added after the freeze** (additions are allowed): `CASE_INTEGRITY_HOLD` (409, R1, TSK-BLB-02-A). It refuses changes to a case whose blob went missing (FN-BLB-02: "case set read-only").

That is 95 + 1 + 6 + 3 + 2 + 1 = 108.

Each entry has a `kind`:

| kind | Count | How it reaches the user | `http_status` |
|---|---|---|---|
| `refusal` | 77 | Top-level DS-24 error of a refused request; `ApiError` accepts only these | 4xx/5xx |
| `kernel` | 15 | `reason_code` of a rejected op (OpResult, EH-KRN); shown in job results and as `gates[]` entries | none |
| `job` | 8 | Reason of a failed job (EH-JOB) | none |
| `measurement` | 3 | Reason of a `NOT_COMPUTED` measurement | none |
| `warning` | 4 | Non-blocking notice; the action proceeds | none |
| `startup` | 1 | The service refuses to start (`CONFIG_TEST_VALUE_IN_PROD`) | none |

Any catalogued code may appear in `gates[]`. For example, approval refused with `VALIDITY_FAILED` can list the kernel codes behind it.

## Target steps (FN-UIX-03)

Every code also has a target step in `jude_api/domain/uix/gate_steps.json` (gate-steps/1). The target step is where the user resolves the code:

- `S1`…`S12`: the WF-MVP-01 steps (MVP_SCOPE §1);
- `SIGN_IN`: sign-in;
- `ADMIN`: administration (users, configuration);
- `CURRENT`: the current screen (a field to fix, a reload or a retry).

The DS-24 envelope carries the target as `step`, both at top level and on each `gates[]` entry. Each `gates[]` entry also carries its own `message_ru`. The job status (FN-JOB-03) carries `step` for its `error_code`. A new code needs a target step, and its Russian label is `step.<TARGET>` in `messages_ru.json`. `tests/test_uix_steps.py` enforces both.

## HTTP statuses

- **`FS`, 53 codes:** the status is stated in the specification, for example `409 GATE_BLOCKED` or `CATEGORY_REQUIRED (422)`.
- **R1 (state gate → 409), 17 codes.** The request is valid, but the object is not in a state that allows the action:
  - the frame, units or association are not confirmed;
  - the version is not saved or not a draft;
  - the approval, prescription or checklist is missing;
  - validity failed, or regeneration is pending or failed.

  The FS itself answers every comparable gate with 409 (`GATE_BLOCKED`, `EXPORT_NOT_RELEASED`, `LANDMARKS_INCOMPLETE`, `DEPENDENCY_SUPERSEDED`, `ZONE_OVERLAP_NOT_ALLOWED`, …).

  The 16 codes are `APPROVAL_HASH_MISMATCH`, `APPROVAL_REQUIRED`, `CHECKLIST_INCOMPLETE`, `COVERAGE_BLOCKED`, `FRAME_NOT_CONFIRMED`, `GATE_NOT_PASSED`, `MEASUREMENT_SET_INVALID`, `NOT_SAVED`, `PRESCRIPTION_MISSING`, `REAPPROVAL_REQUIRED`, `REGEN_FAILED`, `REGEN_PENDING`, `STALE_SOURCE_UNCONFIRMED`, `UNIT_NOT_CONFIRMED`, `VALIDITY_FAILED` and `VERSION_NOT_DRAFT`.
- **R2 (invalid input → 422), 1 code:** `ZONE_CONTOUR_INVALID`. A self-intersecting contour in the request is invalid input, like `PARAM_INVALID`.
- **`platform`, 6 codes:** 500, 404, 405, 422 (two codes) and 428.

## Which tokens are codes

The CI check treats every UPPER_SNAKE token in the FS and the RTM as a code. The only exceptions are the tokens listed in `NON_CODES`, each with its reason:

- document names, such as `TECHNICAL_DESIGN`;
- mathematical symbols, such as `F_S`;
- status values: `NOT_SET`, `NOT_COMPUTED` and `NOT_APPLICABLE`. These carry a reason code; they are not codes themselves.

A new token in either document fails CI until it is catalogued or added to `NON_CODES`. The check never guesses.

## Changing the catalogue

1. **Add the code** to `error_catalogue.json`, with `kind`, `http_status` (refusals only), `message_key = error.<code lower case>` and `sources`.
2. **Add the Russian message** to `messages_ru.json`. Messages are neutral and technical: they never assess the patient or the outcome (see CLAUDE.md, intended-use boundary).
3. **Raise it** with `raise ApiError("CODE", gates=[...])`. An unknown code, or a code that is not a refusal, raises at once.

## Points for sign-off

- **`CONTOUR_NOT_CLOSED` and `CONTOUR_AMBIGUOUS`.** FN-MEA-01 lists them under EH-API, but FN-KMS-02 defines them as reasons of a `NOT_COMPUTED` measurement. They are catalogued as `measurement`: the measurement call succeeds and returns the status with its reason. Make them refusals instead if the UI should get an error.
- **`FRAME_DEGENERATE` and `FRAME_INVALID`** are `job` codes, because FN-ANA-03 computes the frame in a job (EH-JOB). If frame computation becomes synchronous, they need statuses, and that is a new code or a pre-freeze edit.
- **`DUPLICATE_CLINIC_REF`, `LATERALITY_LABEL_MISMATCH` and `TARGET_NOT_REACHED`** are warnings. The FS says the action proceeds.

## Decisions taken (engineering, 2026-11-22)

The user delegated these non-clinical choices to engineering. They were signed off with the freeze on 2026-11-25.

- **`JOB_HANDLER_ERROR`, `JOB_LEASE_EXPIRED` and `JOB_TYPE_UNKNOWN` are kept as `job` codes** (TSK-JOB-02-J). FN-JOB-02 names only `JOB_RESOURCE_LIMIT`, but its algorithm has three more outcomes, each of which needs a code:
  - an infrastructure error after the last attempt;
  - a lease that expired with no attempts left;
  - a job type with no handler.

  They are job-result codes, not HTTP refusals.
- **Worker resource limits have no default in code** (SEC-07). `JUDE_JOB_CPU_SECONDS` and `JUDE_JOB_MEMORY_MB` are deployment settings, and the worker refuses to start without them. The memory limit is added on top of the worker's footprint at fork time, because numba and LLVM already occupy a large address space. `compose.yaml` holds development values only (600 s, 2 048 MB).
- **Job blob I/O reuses `BLOB_MISSING` and `STORAGE_UNAVAILABLE` as job results** (TSK-UIX-02-B, 2026-12-01). The worker loads a job's input blobs before the sandboxed handler runs and stores its outputs afterwards. No new code was added:
  - an input that is missing from the store or fails its hash check fails the job with `BLOB_MISSING`, with no retry;
  - a store that cannot be reached is an infrastructure error: an idempotent job is queued again, and after the last attempt it fails with `STORAGE_UNAVAILABLE`.
- **Display LOD budget and image digest have no default in code** (TSK-UIX-02-B, 2026-12-01).
  - `JUDE_DISPLAY_LOD_FACES` (API) is the display face budget PM-10. It is TBD until BM-04 and the clinic's client inventory (EXT-02, EXT-03). While it is unset, the display-LOD read answers 409 `CONFIG_NOT_SET`. `compose.yaml` holds a development value only (100 000).
  - `JUDE_IMAGE_DIGEST` (worker) is stamped on every OpResult (IF-03). The worker refuses to start without a `sha256:<64 hex>` value. The dev stack builds its images locally and has no registry digest, so `compose.yaml` uses an all-zero placeholder.
  - A display_lod artifact is recorded by the function that owns its source mesh, under that function's audit event. The FS gives a standalone LOD request no event type of its own.
- **Walking skeleton and the FN-CFG-07 stub** (XC-WSK-01, IDR-31; 2026-12-03). No new code was added.
  - `JUDE_ENVIRONMENT` (`production` or `test`, no default) is required by the API and the worker. Only `test` mounts the `/api/v1/dev/wsk` routes and registers the `wsk.prepare.v1` and `wsk.export.v1` jobs, so they are never part of the production contract. `compose.yaml` sets `test`.
  - In production, the API refuses to start if any configuration version carries `test_only` (`CONFIG_TEST_VALUE_IN_PROD`, a start-up code).
  - Every skeleton value is a configuration fixture: the unit, face cap, frame matrices, base plane and extension, work budgets, statements and checklist. They live in `domain/wsk/test_config.json` and are stored as a `test_only` configuration version.
  - An export under a `test_only` approval is recorded but never released. Migration 0009 refuses the release with `TEST_ONLY_VALUE`.
  - The approval's measurement set has no landmarks yet, so its `landmark_set_sha` is the hash of a fixed test-only marker. Its prescription is a synthetic placeholder file labelled `test_only`.
- **`FACE_FLIPPED` (kind `kernel`)** was added for FN-KOP-13 (TSK-KOP-13-K, 2026-12-04).
  - ALG-50 rejects an op that turns a face over (n_f · n_f' ≤ 0, exact near zero per IDR-18), but the FS names only `NON_FINITE`, `SELF_INTERSECTION_CREATED` and `SIGN_CHECK_FAILED`.
  - A flipped face does not have to intersect anything, so reusing `SELF_INTERSECTION_CREATED` would misreport the cause.
  - A face that collapses to zero area is reported the same way.
- **The shapes of the config/1 sections** (TSK-CFG-01-B, 2026-12-04). This decision was delegated by the product owner ("derive from consumers").
  - FN-CFG-01 names 18 sections, but their fields are specified only where a consuming function pins them: plausible_bbox_mm, positive_base, export_frame, display_decimals, time_zone, security, real_patient_data_enabled.
  - Every other section has the smallest shape its consumer's algorithm needs, as stated in `domain/cfg/schema.py`. For example, quality_gate is a list of {metric from the integrity report, threshold, action block|warn}, and review_checklist is {version, items[{CHK id, text}]}.
  - `privacy_records` holds FN-CFG-08's two record IDs.
  - Every section is "NOT_SET" or its exact type, and the schema has no `default`.
  - Cross-field rules (unique codes, min ≤ max, a right-handed export permutation, a non-zero normal, a known time zone) answer `CONFIG_SCHEMA` with JSON pointers.
  - A shape changes by schema version and migration (config/2, IF-07).
- **Account requests reuse `REQUEST_INVALID`** (TSK-IAM-05-B, 2026-11-24). An initial password shorter than 12 characters, or a login outside `[a-z0-9][a-z0-9._@-]{0,63}` after trimming and case-folding, answers 422 `REQUEST_INVALID` with the field as gate detail. No new code was added. FN-IAM-05's own codes (`NAME_REQUIRED`, `LOGIN_TAKEN`, `LAST_ADMIN`) keep their FS meaning.
- **Two codes added for FN-API-01** (TSK-API-01-A, 2026-11-24). FN-API-01 names `IDEMPOTENCY_KEY_REQUIRED` and `VERSION_CONFLICT`, but its algorithm has two more outcomes, and each needs a code:
  - **`IDEMPOTENCY_KEY_REUSED` (422):** the same key is sent with a different request (method, path or body). Replaying the stored response would answer a request the client did not make.
  - **`IF_MATCH_REQUIRED` (428):** a versioned resource is edited without `If-Match`. A missing version is not a stale version, so it is not `VERSION_CONFLICT`.
- **A malformed `Idempotency-Key` or `If-Match` gives `REQUEST_INVALID`** with the header as gate detail. Keys are UUID v4; the text is case-insensitive (RFC 9562) and stored in lower case.
- **`EXTENSION_MISMATCH` (kind `warning`, no HTTP status)** was added for FN-KIO-01 (TSK-KIO-01-K, 2026-11-25). The FS names the notice "extension mismatch" but gives no code. It is raised when the extension names another format family than the content (stl / obj / ply). It never changes the detected format and never refuses the file (FR-010).
- **`TRANSFORM_NOT_RIGID` (kind `kernel`)** was added for FN-KFR-03 (TSK-KFR-03-K, 2026-11-25). ALG-32 lists "scale ≠ 1" among the matrices the guard rejects, but only names `REFLECTION_REJECTED` (det < 0). A matrix with det > 0 that is not a rotation within the DS-06 tolerance 1e-9 (scale, shear) needs its own code; it is not a mirror.
