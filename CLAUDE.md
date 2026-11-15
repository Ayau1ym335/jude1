# Jude — CRO helmet design software
Plan: docs/plan/IMPLEMENTATION_PLAN_v1.0.md; tasks: docs/plan/WORK_BREAKDOWN_STRUCTURE_v1.0.csv
Design: docs/design/ (TD v1.0, FS v1.0). Standards: docs/plan/DEVELOPMENT_STANDARDS_v1.0.md

Rules:
- Work on ONE task ID at a time (e.g. TSK-KIO-02-K). Read its WBS row: deps, completion_criteria, tests, DoD.
- Kernel (packages/kernel) is pure: no I/O, clock, randomness; float64; deterministic.
- Never put default values for clinical/production parameters in code (SAF-02).
- No diagnosis/severity/prescription wording anywhere (FR-045).
- No real scans, patient data or secrets in the repo or prompts — synthetic fixtures only.
- Branch: feat/<TASK-ID>-slug; commits: Conventional Commits + "Task: <ID>" trailer.
- Done = tests at the levels listed in the WBS row pass + CI green.
Commands: just up | just test | just lint