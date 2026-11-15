# Repository Structure v1.0 — Jude

| Field | Value |
|---|---|
| Document | REPOSITORY_STRUCTURE_v1.0.md |
| Version / date | v1.0 · 2026-11-15 |
| Status | Draft for ratification (IDR-09, IDR-34). Implemented by XC-FND-02 / XC-FND-03 / XC-FND-04 |
| Architecture source | TECHNICAL_DESIGN_v1.0 §3 (C0 proxy, C1/C2 web + viewer, C3 FastAPI, C4 worker + kernel K01–K09, C5/C6 Supabase), DATA_STRUCTURES_AND_INTERFACES_v1.0 (IF-01…IF-12) |

## 1. Principles

1. **One monorepo** (GitHub) holding UI, API, worker, kernel, contracts, infrastructure, tests and documentation, so a single PR can change a contract and all its users.
2. **Directory = architectural layer.** Layer rules are enforced by tooling (import-linter for Python, ESLint boundaries for TypeScript), not by convention.
3. **The kernel is a standalone, dependency-light Python package** (`jude_kernel`) with no I/O, database, network, clock or randomness; the API and worker depend on it, never the reverse.
4. **Contracts are generated, versioned artefacts** (OpenAPI, JSON Schemas, fixture sets) stored under `packages/contracts` and checked in CI for unintended breaking changes.
5. **Nothing personal in the repository.** No patient files, no real scans, no secrets; fixtures are synthetic and reproducible from generators.

## 2. Tree

```text
jude/
├── README.md                     # what Jude is, intended-use boundary, quick start
├── CLAUDE.md                     # rules for AI-assisted development (IMPLEMENTATION_PLAN §11.2)
├── LICENSE / NOTICE              # project licence + third-party notices (generated from SOUP list)
├── CODEOWNERS                    # review ownership per directory (DEVELOPMENT_STANDARDS §6)
├── .editorconfig  .gitattributes .gitignore
├── .pre-commit-config.yaml       # ruff, mypy, eslint, prettier, commitlint, secret scan
├── pyproject.toml                # uv workspace root (members: packages/kernel, services/api, services/worker, tools)
├── uv.lock                       # single Python lockfile (exact pins)
├── package.json  pnpm-workspace.yaml  pnpm-lock.yaml   # JS workspace (apps/web, packages/ts-client)
├── Justfile                      # canonical dev commands (just test, just lint, just up, just gen-client)
├── .importlinter                 # Python layer contracts
│
├── apps/
│   └── web/                      # C1 Next.js UI + C2 three.js viewer (TypeScript)
│       ├── src/app/              # routes (W01–W08 screens), layout, intended-use statement placements
│       ├── src/features/<mod>/   # one folder per module: iam, cas, cfg, scn, ana, mea, des, rev, exp, rpt, aud
│       ├── src/viewer/           # three.js scene, jude-mesh/1 decoder, three-mesh-bvh picking (Web Worker)
│       ├── src/shared/           # gate list renderer (FN-UIX-03), number/time formatting (FN-UIX-06), colour LUT (ALG-57)
│       ├── src/i18n/ru/          # all user-facing strings (Russian primary, NFR-05)
│       ├── tests/                # vitest component tests (CT-*)
│       └── e2e/                  # Playwright scenarios UC-02…UC-10 (FN-OPS-08)
│
├── services/
│   ├── api/                      # C3 FastAPI domain API (Python)
│   │   ├── src/jude_api/
│   │   │   ├── main.py           # app factory, routers under /api/v1
│   │   │   ├── platform/         # iam, audit, jobs (enqueue/status), blobstore (IF-04 adapters), errors (DS-24), logging, idempotency
│   │   │   ├── domain/<mod>/     # cas, cfg, scn, ana, mea, des, rev, exp, rpt: service.py, models.py, router.py, schemas.py
│   │   │   ├── permissions.yaml  # IF-09 permission table (role × action × condition)
│   │   │   └── settings.py       # typed settings from environment (no secrets in code)
│   │   ├── migrations/           # Alembic, forward-only; schemas clinical, geometry, governance, audit, ops
│   │   └── tests/                # unit/ and integration/ (Postgres container + storage fake)
│   └── worker/                   # C4 geometry worker (Python)
│       ├── src/jude_worker/
│       │   ├── runner.py         # SKIP LOCKED claim, lease, heartbeat, retry (FN-JOB-02)
│       │   ├── sandbox.py        # child-process parse with rlimits (XC-FND-09)
│       │   ├── scheduler.py      # leader via advisory lock (TD-25): audit verify, blob re-verify, storage backup
│       │   ├── jobs/<mod>/       # parse, integrity, frame, measure, regenerate, review, export, report handlers
│       │   └── render/           # PDF (WeasyPrint) + own rasteriser for deviation images (child process)
│       └── tests/
│
├── packages/
│   ├── kernel/                   # C4 kernel: pure functions (Python package jude_kernel)
│   │   ├── src/jude_kernel/
│   │   │   ├── core/             # MeshArrays (DS-01), jude-arr/1, OpResult (DS-05), runner (IF-03), versions
│   │   │   ├── shared/           # predicates (orient2d/3d), bvh, canonical hashing helpers
│   │   │   ├── k01_io/           # ALG-01…06
│   │   │   ├── k02_validate/     # ALG-07…13
│   │   │   ├── k03_frames/       # ALG-30…32, ALG-52 transform part
│   │   │   ├── k04_anchors/      # ALG-33, ALG-34, ALG-43
│   │   │   ├── k05_measure/      # ALG-23, ALG-35…39
│   │   │   ├── k06_ops/          # ALG-14…18, -24…26, -46…50 + op registry entries
│   │   │   ├── k07_compare/      # ALG-40, ALG-41
│   │   │   ├── k08_replay/       # ALG-53…55, registry (ALG-61)
│   │   │   └── k09_export/       # manifest build/validation (ALG-52)
│   │   └── tests/unit/           # UT-*/PT-* close to the code
│   ├── contracts/                # generated + versioned contracts
│   │   ├── openapi/openapi.json  # IF-01 contract of record (generated, diff-checked)
│   │   ├── schemas/              # config/1, job/1, audit/1, integrity/1, validity/1, deviation/1, jude-manifest/0.1, error/1, op params
│   │   └── formats/              # jude-arr/1, jude-mesh/1 byte-layout specs + test vectors
│   └── ts-client/                # generated TypeScript client (openapi-typescript), never edited by hand
│
├── tests/                        # cross-package suites
│   ├── fixtures/                 # T1–T15 generators + frozen small files + hashes (no real scans)
│   ├── geometry/kNN_*/           # TT-V suites (GT-*, RT-*) per kernel package
│   ├── golden/                   # golden hashes per kernel image (T9 references)
│   ├── oracle/                   # ORC-* runners for CGAL/PyMeshLab/trimesh (run only in the oracle container)
│   ├── system/                   # ST-* smoke and walking skeleton (XC-WSK-01)
│   ├── security/                 # SEC-* suites (upload abuse, authz matrix, CSRF, TLS checks)
│   └── performance/              # BM-01…BM-07 harnesses; results written to docs/benchmarks/
│
├── tools/                        # developer tooling (Python, not shipped)
│   ├── lint_wording/             # FN-OPS-01 wording + localisation lint (no diagnosis/severity terms)
│   ├── soup/                     # FN-OPS-02 licence allow-list + SOUP list generator
│   ├── trace/                    # WBS/RTM/test-ID consistency checker, plan generator (gen_wbs.py)
│   └── fixtures_gen/             # FN-OPS-06 phantom and defect generators (shared with tests/fixtures)
│
├── scripts/
│   ├── dev/                      # bootstrap, seed test-only configuration, reset local DB
│   └── ops/                      # backup/restore (restic), purge procedure (FN-CAS-08), account review, deployment helpers
│
├── infra/
│   ├── docker/                   # Dockerfiles: web, api, worker, oracle (GPL tools; never pushed to the release registry)
│   ├── compose/                  # compose.dev.yml, compose.staging.yml, compose.pilot.yml
│   ├── caddy/                    # C0 reverse proxy config (TLS, /api routing, upload size cap)
│   └── supabase/                 # role/grant SQL, bucket policy definitions, verification scripts (X-07)
│
├── config/
│   ├── test-only/                # test_only configuration documents (cannot be published to production, FN-CFG-07)
│   └── env/                      # .env.example per environment (no secrets)
│
├── docs/
│   ├── plan/                     # this planning set (IMPLEMENTATION_PLAN, MVP_SCOPE, WBS, roadmap, standards, test plan, risks)
│   ├── design/                   # TD v1.0 set, FS v1.0 (read-only copies with version hashes)
│   ├── adr/                      # ADR-0001… (new technical decisions after IDR set)
│   ├── runbooks/                 # FN-BLB-04, FN-CAS-08, FN-OPS-05, FN-IAM-06, deployment, incident
│   ├── experiments/              # X-01…X-08 reports
│   ├── benchmarks/               # BM-01…BM-07 results (CSV + summary)
│   ├── milestones/               # Mx-exit.md review records
│   ├── deployment/               # DEPLOYMENT_RECORD.md (region, image digests, adapter versions)
│   └── user/ru/                  # user guide (XC-PLT-12)
│
└── .github/
    ├── workflows/                # CI/CD (§5)
    ├── pull_request_template.md  # task/function/requirement/test IDs, DoD checklist
    ├── ISSUE_TEMPLATE/           # task, defect, experiment
    └── dependabot.yml            # weekly, grouped; kernel-path updates labelled "determinism-review"
```

## 3. Layer → directory mapping and import rules

| Layer (TD v1.0 §3.1) | Directory | May import | Must not import |
|---|---|---|---|
| UI Layer | `apps/web` | `packages/ts-client`, three.js | Anything Python; no geometry decisions |
| Application Layer | `services/api/src/jude_api/platform`, `services/worker/src/jude_worker/runner.py` | domain, kernel (via worker only), contracts | — |
| Domain Layer | `services/api/src/jude_api/domain/*` | platform (audit, jobs, blobstore interfaces), contracts | `jude_kernel` heavy ops in request path (hashing helpers only), other domain modules' internals |
| Geometry Engine | `packages/kernel/src/jude_kernel` | numpy, scipy, numba, jsonschema, stdlib (no os/io/socket/time/random) | `jude_api`, `jude_worker`, DB drivers, HTTP, filesystem |
| Data Layer | `services/api/migrations`, `jude_api/platform/blobstore`, `infra/supabase` | SQLAlchemy, psycopg, storage SDK | — |
| Import/Export Layer | `jude_kernel/k01_io`, `k09_export`, `jude_api/domain/exp`, `jude_worker/jobs/scn` | kernel, platform | — |
| Validation Layer | `jude_kernel/k02_validate`, `jude_api/domain/rev`, SCN gate code | kernel, platform | — |
| Security and Audit Layer | `jude_api/platform/iam`, `platform/audit`, `permissions.yaml`, `infra/caddy` | — | Update/delete paths on audit tables |

Import-linter contracts (excerpt): `jude_kernel` is independent; `jude_kernel` forbids `os`, `io`, `socket`, `time`, `random`, `datetime`, `pathlib`, `sqlalchemy`, `httpx`; `jude_api.domain.*` modules are independent of each other except through declared service interfaces; tests may import anything.

## 4. Configuration

| Kind | Location | Rule |
|---|---|---|
| Application settings | Environment variables read by typed settings classes | `.env.example` committed; real values only in the secret store of the host / GitHub Environments |
| Secrets | Host secret store; GitHub Environments for CI deploy | Never in the repository; secret scanning in pre-commit and CI |
| Clinic configuration (clinical/production values) | Database (config/1 documents, FN-CFG-*) | Never in code or repo; test-only documents in `config/test-only/` carry `test_only: true` |
| Engineering constants (e.g. n_max, snap limit factor) | `jude_kernel/core/constants.py` with source reference | Each constant cites its decision (IDR/BM) |
| Feature switches | Configuration keys (e.g. optional second approver, FR-141) | Default off; changes versioned and audited |

## 5. CI/CD

| Workflow | Trigger | Stages (GTS §7) | Blocks |
|---|---|---|---|
| `ci.yml` | Every PR and push to `main` | lint (ruff, mypy, eslint, tsc, wording lint, import-linter, schema checks) → unit (kernel + domain, UT/PT) → determinism (T9 golden hashes; 100-run on nightly) → integration (API + Postgres + storage fake; VER-12/13) → contract diff (OpenAPI, schemas) | Merge |
| `oracle.yml` | Nightly + PRs touching `packages/kernel` | Build oracle container (CGAL, PyMeshLab, trimesh) → ORC-* comparisons | Release; PRs labelled `kernel` |
| `security.yml` | Nightly + release | Dependency scan (CVSS ≥ 7.0 fails, SD-04), licence allow-list + SOUP list, secret scan, upload-abuse fixtures | Release |
| `e2e.yml` | Nightly on `main` + release | Playwright UC-02…UC-10 on the supported browser matrix (after EXT-02) | Release |
| `perf.yml` | Weekly + manual | BM-01 trend tracking (report only until budgets exist) | Report only |
| `release.yml` | Tag `v*` | Build and sign images (web, api, worker) with digests → SOUP list + NOTICE → release notes → push to registry (oracle image excluded) | — |
| `deploy.yml` | Manual approval | Deploy tagged images to staging or pilot via compose; record digests in DEPLOYMENT_RECORD; smoke test; restore drill on pilot cut-over | — |

Environments: **dev** (local compose, storage fake, synthetic data), **staging** (container host + Supabase staging project, synthetic data; VER-22 inspected here), **pilot** (container host + Supabase pilot project; real data only after VER-22). Each environment has its own Supabase project and credentials.

## 6. Branch protection and ownership

- `main` protected: required checks from `ci.yml`, linear history (squash merge), ≥ 1 approving review, CODEOWNERS review required.
- CODEOWNERS: `packages/kernel/**` and `tests/geometry/**` → kernel engineer + QA (geometry); `jude_api/platform/audit/**`, `platform/iam/**`, `permissions.yaml`, `infra/**` → engineering lead; `apps/web/src/i18n/**` → frontend engineer + product owner (wording).
