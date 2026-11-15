# Development Standards v1.0 — Jude

| Field | Value |
|---|---|
| Document | DEVELOPMENT_STANDARDS_v1.0.md |
| Version / date | v1.0 · 2026-11-15 |
| Status | Draft for ratification (IDR-34). Enforced by XC-FND-04 tooling and CI |
| Applies to | All code, tests, configuration and documentation in the Jude repository, including code produced with AI assistance (§12) |

## 1. Non-negotiable product rules (checked in review and by lint)

| ID | Rule | Source | Enforcement |
|---|---|---|---|
| R-01 | No diagnosis, severity, candidacy or prescription wording in UI, reports, logs or API messages | FR-045, NFR-06, SAF-01 | FN-OPS-01 wording lint (merge-blocking) |
| R-02 | No default value in code for any clinical or production key (thresholds, magnitudes, landmark sets, frames, checklists, ranges) | SAF-02, DEC-029, INV-12 | Meta-test over op schemas + config schema; review |
| R-03 | Kernel functions are pure: no I/O, clock, randomness, global state, environment reads | 07 §4.3, TD-16 | import-linter; review |
| R-04 | Determinism: float64 in kernel; fixed iteration and summation order; numba fastmath off and parallel off; BLAS/OMP threads = 1 | ADR-010, TD-19, TD-21 | Determinism stage (golden hashes, 100-run) |
| R-05 | No silent repair: every topology change is a recorded, versioned op | 05 §6.2, ALG-22 | Review; replay tests |
| R-06 | Any behaviour change of a recorded op bumps its `op_version`; old versions stay registered | FN-KRP-04 | Registry snapshot test |
| R-07 | Geometry results are labelled "geometric check" and never as clinical suitability | FR-082 | Wording lint; review |
| R-08 | No patient data, real scans or secrets in the repository, logs, test fixtures, issues or AI prompts | SEC-18, DEC-019 | Secret scan; review; §12 |
| R-09 | Every state change writes its audit event in the same transaction | ADR-012, FR-120 | VER-13 audit completeness suite |
| R-10 | Server-side authorisation for every endpoint via the permission table | SEC-02, FR-130 | VER-12 permission matrix suite |

## 2. Coding standards

### 2.1 Python (kernel, API, worker, tools)

- Python 3.12; formatting and linting by **ruff** (format + lint rule sets E, F, W, I, B, UP, SIM, PL, N, RUF, S for non-test code); line length 100.
- Type checking by **mypy --strict** for `jude_kernel`, `jude_api`, `jude_worker`; `Any` only with a comment explaining why.
- numpy arrays carry dtype and shape in type aliases (`F64x3 = npt.NDArray[np.float64]`) and are validated at kernel entry (`require_shape`); arrays crossing the kernel boundary are C-contiguous little-endian.
- Units in names: every length is `*_mm`, angles `*_deg` or `*_rad`, volumes `*_mm3`; no unit-less floats in signatures for physical quantities.
- No mutable default arguments; dataclasses (`frozen=True, slots=True`) or pydantic models for value objects; pydantic only at the API boundary.
- Exceptions: kernel raises nothing for expected geometric conditions — it returns `OpResult(status="rejected", reason_code=…)`; unexpected conditions propagate and are mapped to `failed` by the runner (EH-KRN).
- SQL: SQLAlchemy 2 Core/ORM with explicit transactions; no raw string interpolation; every query scoped by case where applicable.
- Docstrings (Google style) on every public function; kernel docstrings cite the Function ID and ALG ID and state preconditions, invariants and complexity.

### 2.2 TypeScript (web)

- TypeScript strict mode (`strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`); ESLint (typescript-eslint strict, react-hooks, jsx-a11y, boundaries) + Prettier.
- Server calls only through the generated client (`packages/ts-client`); no hand-written fetch to `/api`.
- No geometry computation that influences stored data in the browser (TD-01); viewer computations are display-only (picking hints, LOD rendering).
- All user-facing text in `src/i18n/ru/*.json`; components never contain literal Russian or English UI strings.
- Heavy work (payload decode, BVH build) in Web Workers; main thread budget respected (BM-04).

### 2.3 SQL and migrations

- Alembic, forward-only; one migration per PR that changes schema; migration test on an empty database in CI.
- Naming: tables singular snake_case in their schema (`geometry.design_version`); PK `id`; FKs `<table>_id`; timestamps `*_at` (UTC, `timestamptz`); CHECK constraints for enums, det, non-negative sizes.
- Grants are part of migrations; the audit schema never receives UPDATE/DELETE grants for application roles.

## 3. Naming conventions

| Object | Convention | Example |
|---|---|---|
| Python packages / modules | snake_case; kernel packages `kNN_<area>` | `jude_kernel.k06_ops.zone_falloff` |
| Python classes / functions / constants | PascalCase / snake_case / UPPER_SNAKE | `MeshArrays`, `close_base()`, `MAX_FACES` |
| TS components / hooks / files | PascalCase / useCamelCase / kebab-case files | `DeviationLegend`, `useJobStatus`, `deviation-legend.tsx` |
| Kernel op type names | `<domain>.<verb_or_noun>` + integer version | `positive.close_base` v1, `zone.normal_falloff` v1 |
| Job types | `<name>.v<N>` | `regenerate.v1` |
| API paths | `/api/v1/<plural-resource>/{id}/<sub-resource>` kebab-case | `/api/v1/cases/{id}/scans` |
| Error codes | UPPER_SNAKE from the frozen catalogue `error/1` | `PRESCRIPTION_MISSING` |
| Audit event types | `<object>.<action>` | `design_version.approved` |
| Test files | `test_<unit>.py`; test functions `test_<behaviour>__<condition>` | `test_close_base__rejects_two_contours` |
| Test IDs in markers | `@pytest.mark.req("FR-173")`, `@pytest.mark.fn("FN-KOP-06")`, `@pytest.mark.tc("TC-FR-173")` | used by the traceability checker |
| Branches | `<type>/<TASK-ID>-<short-slug>` | `feat/TSK-KOP-06-K-close-base` |
| Fixtures | `T<n>_<name>_<variant>` + sha256 in `fixtures.lock` | `T2_open_head_neck_v1` |

IDs from the plan (FN-, TSK-, XC-, IDR-, ALG-, TD-, requirement IDs) are used verbatim and never renumbered.

## 4. Branching strategy

- **Trunk-based development** on `main` with short-lived branches (target ≤ 3 working days; > 5 days requires splitting the task).
- One task ID per branch and PR; subtasks may be separate commits within it.
- Unfinished user-visible features are hidden behind configuration switches, not long-lived branches.
- Releases are tags on `main` (`v1.0.0-rc.N`, `v1.0.0`); hotfix branches `hotfix/<ID>` only from a release tag, merged back immediately.
- Experiments (X-xx) live on `exp/<X-ID>` branches; only the report and harness are merged.

## 5. Commit conventions

- **Conventional Commits**: `<type>(<scope>): <summary>` with types feat, fix, refactor, perf, test, docs, build, ci, chore, revert; scope = module code in lower case (`kop`, `rev`, `infra`).
- Mandatory trailers: `Task: TSK-KOP-06-K`; optional `Refs: FR-173, ALG-24, IDR-01`. A commit that changes a recorded op's behaviour includes `Op-Version: positive.close_base 1→2`.
- `BREAKING CHANGE:` footer for any change to `/api/v1`, schemas or byte formats (requires an ADR).
- commitlint enforces the format; squash-merge keeps the PR title as the commit subject.

## 6. Code review

| Rule | Detail |
|---|---|
| Who | ≥ 1 approving reviewer; CODEOWNERS for owned paths; the author never approves |
| Independence | TT-V (geometric verification) is written or reviewed by someone who did not write the TT-K task |
| Safety-critical paths (two reviewers) | Approval binding (FN-REV-04), export release (FN-EXP-02), audit chain (FN-AUD-01/06), permissions (FN-IAM-04), erasure (FN-BLB-04/FN-CAS-08), predicates and self-intersection (XC-SHR-01, FN-KVL-05), op registry (FN-KRP-04) |
| Size | ≤ 400 changed lines excluding generated files and fixtures; larger PRs are split |
| Checklist (PR template) | Task/function/requirement/test IDs listed; acceptance criteria met; tests added at the right level; no clinical defaults; wording lint clean; migrations reversible-by-forward-fix; logs contain no personal data; docs/ADR updated; op_version bumped if behaviour changed |
| Turnaround | First review within 1 working day |

## 7. Dependency management

- Python: **uv** workspace with a single `uv.lock`; JS: **pnpm** workspace with `pnpm-lock.yaml`; exact versions only.
- New dependency = PR with justification, licence (must be on the ADR-011/TD-23 allow-list: MIT, BSD, Apache-2.0, ISC, MPL-2.0, Zlib, LGPL dynamic, Unlicense/PD, 0BSD, CC0, PSF-2.0), maintenance status and SOUP entry; GPL/AGPL never in shipped images (oracle container only).
- **Dependabot** weekly, grouped by ecosystem; kernel-path packages (numpy, scipy, numba, fast-simplification, jsonschema) labelled `determinism-review` and merged only after golden-hash regression passes (R-29).
- Vulnerabilities: CVSS ≥ 7.0 blocks a release (SD-04); fixed or formally waived with an expiry date.
- SOUP list generated per release (`tools/soup`) with name, version, licence, purpose, risk class.

## 8. Logging

| Aspect | Standard |
|---|---|
| Format | Structured JSON lines: `ts` (UTC ISO-8601), `level`, `service`, `event`, `correlation_id`, `user_id` (internal ID only), `case_id` (pseudonymous), `job_id`, `task`-free message |
| Levels | DEBUG (dev only), INFO (state transitions, job start/end), WARNING (recoverable anomalies, retries), ERROR (failed requests/jobs), CRITICAL (data integrity: chain break, hash mismatch) |
| Correlation | `correlation_id` created at the proxy/API, passed into job payloads and kernel reports; returned in DS-24 errors |
| Prohibited content | Names, birth dates, prescription content, file names supplied by users, raw mesh data, tokens, passwords, connection strings (R-08); a log-scrubbing test seeds identifiers and asserts absence |
| Audit vs logs | Audit events (FN-AUD-01) are records with legal meaning and live in the database; logs are operational and rotated (retention per Z-OPS policy) |
| Kernel | No logging inside the kernel (purity); diagnostics travel in `OpResult.report` |

## 9. Error handling

| Policy | Rule |
|---|---|
| EH-KRN (kernel) | Precondition/validity violations → `OpResult(status="rejected", reason_code)`; never partial geometry; unexpected exceptions → runner marks `failed` |
| EH-JOB (jobs) | Deterministic rejections fail without retry; infrastructure errors retry while attempts < 3 and the job type is idempotent; export release step never retried; completion handler commits result + domain change + audit atomically |
| EH-API (sync) | Every error → DS-24 `{error, http_status, message_ru, gates[], correlation_id}` with a code from `error/1`; 4xx for client/gate conditions, 409 for version conflicts (If-Match), 5xx only for server faults; stack traces never leave the server |
| EH-UI | UI renders gate lists from DS-24 and links to the next required step (FN-UIX-03); no silent retries of mutations; idempotency keys on all mutations |
| EH-PROC / EH-CI | Procedures halt on the first failed step and leave a record; CI stages fail with machine-readable reports and publish no partial artefacts |
| Last valid state | A failed or rejected regeneration keeps the last valid geometry (SAF-09) |

## 10. Documentation standards

| Artefact | Standard |
|---|---|
| Code | Docstrings with Function/ALG IDs; module headers state the layer and allowed imports |
| ADR | `docs/adr/ADR-NNNN-<slug>.md`: context, options, decision, consequences, status, decided by, date; continues numbering after the 07/TD sets |
| Runbooks | Purpose, preconditions, steps with expected records, rollback, verification; tested by OT-* dry runs |
| API | OpenAPI generated from code; descriptions in English, `message_ru` examples for every error |
| Experiments / benchmarks | Protocol, environment (CPU, RAM, image digest, versions), raw data, median/p95, conclusion, decision proposal |
| Changelog | Generated from Conventional Commits per release; manual "Known limitations" section |
| Plan traceability | WBS regenerated by `tools/trace/gen_wbs.py` after any scope/estimate change; `tools/trace/check` verifies requirement ↔ task ↔ test links in CI (nightly) |

## 11. Definition of Done

**DoD-STD (every task):** acceptance/completion criteria of the WBS row met · code reviewed and merged to `main` · all merge-blocking CI stages green · tests at the levels named in the WBS row added and passing · no new lint, type or wording violations · logs free of personal data · documentation updated (docstrings, ADR/runbook if applicable) · traceability markers (task, FN, requirement, TC) present · no TODO without a linked task ID.

| Code | Additional criteria |
|---|---|
| DoD-K | Pure function verified by import rules; OpResult contract; property tests with fixed seed; determinism (identical hash on 3 consecutive runs locally, 100 runs in nightly); complexity matches ALG entry on BM-01 sizes; op registered with schema (no clinical defaults) and op_version |
| DoD-V | Fixtures listed in the WBS row exercised; tolerances from DEC-025 only; invariants and edge cases from GTS §6 covered; golden hashes committed; oracle comparison report attached (where an oracle exists); reviewer ≠ K-task author |
| DoD-B | Endpoint in OpenAPI; permission-table rows + VER-12 tests; audit events + VER-13 tests; migration tested; error codes from `error/1`; idempotency and If-Match where applicable |
| DoD-U | Russian strings only via i18n; component tests; gate lists rendered from DS-24; keyboard and screen-reader basics (jsx-a11y clean); intended-use statement placement unchanged |
| DoD-J | Idempotency rule documented; failure and retry paths tested; atomic completion verified by fault injection |
| DoD-A | Unit + integration tests; error mapping; latency recorded if on a hot path |
| DoD-O | Runbook dry-run on staging produces the expected records (OT-*) |
| DoD-C | Seeded violation fails the stage; clean tree passes; stage documented in GTS §7 mapping |
| DoD-X | Experiment report with environment, raw data and recommendation; decision proposal recorded |
| DoD-D | Document published to the project; decisions/approvals recorded with date and role |
| DoD-P | External record (inspection, verification, review) signed by the named role and stored |

## 12. AI-assisted development (Claude Code)

- Work one task ID at a time; the PR description states task, function, requirement and test IDs and lists what was verified.
- Claude Code may write code, tests and documentation; humans approve merges, sign decisions (IDR/ADR), perform VER-22, physical verification and clinical inputs.
- Never paste real scans, prescriptions, patient identifiers, credentials or production data into prompts or the repository (R-08); use synthetic fixtures only.
- Generated code follows these standards and passes the same CI gates; no lowering of thresholds, deletion of failing tests or golden-hash updates without an explicit reviewed justification and op_version/kernel_version review.
