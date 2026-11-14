# Documentation Audit

> Audit date: 2026-11-06 · Documents reviewed: `README.md`, `AGENTS.md`, `frontend/AGENTS.md`, `frontend/CLAUDE.md`, `docs/architecture.md`, `docs/blockers.md`, `docs/fix_report.md`, `docs/cleanup_report.md`, plus in-code module docstrings.
> **Policy:** historical reports (`fix_report.md`, `cleanup_report.md`, `blockers.md`) are **preserved unchanged**. This audit annotates them. `README.md`, `AGENTS.md` and `architecture.md` are living documents to be rewritten in phase P5, after the code changes.

## 1. Claim-by-claim verification

| Doc | Claim | Reality (verified) | Action |
|---|---|---|---|
| README, architecture, AGENTS | Next.js 15 | `next 16.2.10` (`frontend/package.json:15`); `frontend/AGENTS.md` warns of breaking changes | update (P5) |
| README, cleanup_report | Frontend tests on Jest, "32 jest tests" | `node:test` via `npx -y tsx --test` (`package.json:10`); Jest not installed | update README; annotate report |
| README §Backend env | `SUPABASE_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SECRET_KEY` in `backend/.env` | code reads `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` (fallback `SUPABASE_SERVICE_ROLE_KEY`) from `.env.local` first; `SUPABASE_KEY`/`SECRET_KEY` unused | update |
| README features | "Валидация… watertightness" | implemented, but contradicts PO Q5 (open neck allowed) | update after GEO-07 |
| README features | "Локальная коррекция: добавление/снятие объёма" | Laplacian smoothing only; no add-volume; UI not mounted | update (GEO-08, BL-03) |
| README features | "Версионирование: каждая правка — отдельная версия" | versions created but not chained; UI never creates versions | update (GEO-04, BL-04) |
| README features | "RLS на всех таблицах" | RLS enabled, but backend bypasses via service role | correct the security section (SEC-02) |
| README thresholds table | CVAI 3.5 / 6.25; CI severe <70/>90; CVA 5/10 mm | code: 3.5/7/10 (unused); no CI severity; no CVA constants | **remove**; per PO Q2 thresholds come from clinic protocol |
| README structure | `src/components/` = "унаследованные JSX" | they are the **active** implementations | update |
| architecture.md | Frontend route `viewer/[scanId]` | `projects/[projectId]/viewer` | update |
| architecture.md | Tables `measurements`, `patients.org_id`, `patients.product_type` | `head_measurements`; `patients.clinic_id`; `product_type` is on `projects` | update |
| architecture.md | RLS "via JWT claim" | via `user_profiles.clinic_id` subqueries | update |
| architecture.md | Constants `CVAI_MILD_THRESHOLD`, `CVAI_MODERATE_THRESHOLD`, `CVAI_SEVERE_THRESHOLD`, `CI_NORMAL_MIN/MAX`, `CVA_MILD_MM`, `CVA_MODERATE_MM` | none exist; actual names `CVAI_THRESHOLD_*`, `CI_REFERENCE_*` | update |
| architecture.md | `TrimLinesPanel → /geometry/geodesic-curve → TrimLineDrawer` flow | components exist but are mounted nowhere | update |
| architecture.md | — | omits landmarks, workflow, units, zones, head frame, Storage access from browser | add |
| AGENTS.md | `Settings` (pydantic-settings) in `core/config.py` | plain `os.getenv` | fix code (BE-01), then doc |
| AGENTS.md | Use `AppError`, `NotFoundError`, `PermissionError` | `AppError`/`PermissionError` don't exist | fix code, then doc |
| AGENTS.md | "Никогда не пропускай защиту эндпоинтов" | 17 routes unprotected (SEC-01) | fix code |
| AGENTS.md | "Не пиши fetch(...) напрямую в компонентах" | ≈20 direct fetches (FE-03) | fix code |
| AGENTS.md | "Каждый новый модуль требует теста" | scans, landmarks, trim_lines, versioning, validator, preview untested | fix tests |
| AGENTS.md | "тесты с service_role обходят RLS намеренно" | production code uses service role too | clarify |
| AGENTS.md | "Ветка `cleanup/structure` содержит все структурные изменения после `fix/broken`" | all branches merged into `main` | update |
| AGENTS.md links | `../README.md`, `../docs/...` | paths are relative to repo root, so `../` is wrong from `AGENTS.md` at root | fix links |
| blockers.md GEO-001 | "Планируемое решение: Неделя 10" — decimation, caching | neither implemented; only executor + timeout | annotate (historical) |
| blockers.md GEO-002 | Dev components `RaycastTest`, `GeodesicCurveTest` active in development | not present anywhere in `frontend/` | annotate |
| blockers.md GEO-003 | test via `/projects/{id}/viewer`, button «✏️ Линия» | trim-line UI not mounted on that route | annotate |
| fix_report §2 | paths `app/routers/scans.py`, `app/geometry/validator.py` | moved to `app/api/`, `app/services/geometry/` | annotate |
| fix_report §2 step 4 | 3 line types `proximal/ankle/distal` | DB/API now allow 6; frontend still uses legacy 3 | annotate |
| fix_report §1 | 64 tests pass | 116 at audit time | historical — no action |
| cleanup_report step 5 | "eliminate component duplicates" (fea1ff6) | 10 byte-identical duplicates exist (FE-01) | annotate |
| cleanup_report limits | "`test_rls.py` требует живого Supabase" | it only reads SQL files from disk | annotate |
| cleanup_report step 6 | "заменены все `any`" in `lib/api.ts` | `ApiResponse = Record<string, any>` remains | annotate |
| `api/head_measurements.py:81,156` docstrings | "Supabase RLS ограничивает доступ клиникой" | false while service key used | fix with SEC-02 |
| `services/versioning.py:6` | "ЗАГЛУШКА — НЕ ЗАВЕРШЕНА", bucket `scans` | implemented; bucket `scan-files` | fix |
| `api/scans.py:7-8` | "Валидация … сюда пока НЕ подключена" | connected | fix |
| `api/workflow.py:119` | "переход выполнен на бэкенде" | step not persisted by endpoint | fix with BL-01 |

---

### DOC-01 — README and architecture.md materially outdated
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Evidence:** See rows 1–16 of the table above.
- **Impact:** Onboarding errors (environment variables, test runner, routes). The threshold table may be mistaken for an approved clinical standard (CLIN-01).
- **Recommendation:** In P5, regenerate both from the audit, link to [CURRENT_SYSTEM_ARCHITECTURE](CURRENT_SYSTEM_ARCHITECTURE.md), and remove the thresholds table in favour of a pointer to clinic protocol settings (Q2).
- **Dependencies:** P0–P3 code changes (document the target state only once it exists).
- **Regression risk:** None.

### DOC-02 — AGENTS.md prescribes non-existent APIs
**Severity:** High (AI agents and new contributors act on it) · **Status:** CONFIRMED-CODE
- **Evidence:** The `Settings`, `AppError` and `PermissionError` rules; the stale branch note; broken relative links.
- **Impact:** Generated code imports symbols that don't exist, or creates a second, parallel convention.
- **Recommendation:** Until BE-01 lands, add a short "Known deviations" note, or update AGENTS.md in the same PR that introduces `Settings` and `AppError`.
- **Regression risk:** None.

### DOC-03 — blockers.md describes plans and components that were never delivered
**Severity:** Low · **Status:** CONFIRMED-CODE
- **Recommendation:** Keep the file as history. Add a new file, `docs/blockers_status_2026-11.md`, that records the current status of GEO-001..003 and links to GEO-09, BL-03 and DOC-05.

### DOC-04 — Historical reports contain claims later contradicted
**Severity:** Low · **Status:** CONFIRMED-CODE
- **Recommendation:** Don't edit them. Reference this table from a new `docs/audit/` index (this folder) so readers know which claims no longer hold.

### DOC-05 — Missing technical specifications and requirements
**Severity:** High · **Status:** CONFIRMED (absence)

| Missing document | Why needed | Input available |
|---|---|---|
| Coordinate-system & units spec | GEO-01, GEO-05 | PO Q6 |
| Versioning model spec | GEO-04, DB-13 | PO Q7 |
| Clinical algorithm spec + changelog (`algorithm_version`) | CLIN-02/03 | PO Q2–Q4, pending [КЛИНИКА] |
| Clinic protocol settings schema | CLIN-01, DB-12 | PO Q2, Q3, Q8 |
| Scan acceptance rules (holes, neck opening) | GEO-07 | PO Q5 |
| Correction operation spec | GEO-08 | PO Q8 |
| Shell / export spec | steps 5–6 | PO Q9 (deferred) |
| Tenancy, roles & permission matrix | SEC-01/02/05 | PO Q1 |
| Threat model & data-protection notes (pseudonymisation, audit, erase) | SEC-12/13, DB-09 | PO Q10, pending [ЮРИСТ] |
| API contract (exported OpenAPI, versioning policy) | FE-02 | — |
| ERD | — | [CURRENT_SYSTEM_ARCHITECTURE §5](CURRENT_SYSTEM_ARCHITECTURE.md#5-data-model-and-versioning) |
| Deployment runbook (Vercel + Railway + 2 Supabase projects) | CI-02 | PO Q11, Q11a |
| OFC pilot validation protocol | CLIN-04 | PO Q4 |

### DOC-06 — Wording review for regulated terms
**Severity:** Medium · **Status:** CONFIRMED-CODE
- **Expected (PO Q10):** Don't use «диагностика» or «лечение». The software class as a medical device is undetermined **[ЮРИСТ]**.
- **Evidence:** A search found **no** «диагностика» or «лечение» in code or docs. Related terms that legal should review:
  - «краниальной терапии» (`frontend/app/patients/page.tsx:96`, `backend/app/schemas/patient.py:15`, `backend/app/core/clinical_defaults.py:52`);
  - the code comment «не клинический диагноз» (`frontend/src/components/HeadMetricsPanel.jsx:443`);
  - the severity labels «Норма / Лёгкая / Средняя / Тяжёлая» (CLIN-01);
  - asymmetry direction texts («уплощена / срезана»).
- **Recommendation:** Keep a wording glossary in `docs/`, add a lint (a grep in CI) for forbidden terms, and have legal review the listed phrases.
- **Regression risk:** None.
