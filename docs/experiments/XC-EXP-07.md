# XC-EXP-07 — X-07 Supabase Storage immutability and backup/restore

| Field | Value |
|---|---|
| Task | XC-EXP-07 (X-07): evidence for TD-13, TQ-03, MA-05 |
| Requirements | SEC-08, FR-011, SEC-11 |
| Decision it informs | IDR-07 (deployment and backup), and through it XC-FND-08 (the Supabase blob store, IF-04) |
| Status | **Prepared, not run.** The product owner decided on 2026-12-18 that the only known cloud project (the one in the local `.env.supabase`) must not be used. This needs a separate scratch project and, for the drill, a backup account at another provider. |

## 1. Questions

1. **Immutability:** can the credential the API would use for Storage (IF-04) overwrite, move or delete an object once it is stored? FR-011 and SEC-08 require originals and artifacts to stay byte for byte.
2. **Backup and restore:** does a separate encrypted restic backup of a bucket, kept at another provider, restore every object with its SHA-256 intact (SEC-11, MA-05)?

## 2. Method

The harness is in `infra/experiments/x07/`. Every object is synthetic; no patient data is used.

- **`probe.py immutability OUT_DIR`:** each run stores a fresh object under its content address `<sha[:2]>/<sha>` with the app credential. It then tries each way of changing it once:
  - a second upload without upsert;
  - an upload with `x-upsert: true`;
  - a PUT update;
  - a move;
  - a copy of another object onto the key;
  - a single delete;
  - a batch delete by prefix.

  After each attempt it downloads the original and compares its SHA-256. It writes `results.csv` (status, allowed, intact afterwards, latency), `env.json` (date, project host, Storage version, client) and `summary.json`: per attempt, how many were allowed and how many left the original intact, with median and nearest-rank p95 latency, plus the verdict `app_credential_cannot_change_objects`.
- **`backup_drill.sh OUT_DIR`:** exports the scratch bucket, backs it up with restic (encrypted) to `RESTIC_REPOSITORY` at another provider, restores the latest snapshot, and checks every restored file's SHA-256 against its name. It writes `drill.csv` with the time of each step.

**Safety.** Nothing has a default. The probe refuses to start:
- without all of `X07_URL`, `X07_APP_KEY`, `X07_ADMIN_KEY`, `X07_BUCKET`, `X07_RUNS`;
- without `X07_CONFIRM` set to exactly `scratch project, synthetic data only`;
- if `X07_URL` is not https;
- if `X07_URL` equals `SUPABASE_URL`, the configured project.

## 3. Protocol

1. Create a scratch Supabase project in the region intended for production (IDR-07), and a private bucket `x07` in it.
2. Give the probe the credential the API will use for Storage. Run 20 times: `X07_RUNS=20 … probe.py immutability docs/experiments/XC-EXP-07/run1`.
3. If the credential is the project's service key: record that it bypasses row-level security. Repeat step 2 with a restricted credential whose Storage policies allow only INSERT and SELECT on the bucket, as `run2`.
4. Install restic. Create a repository at another provider or account, then run `backup_drill.sh docs/experiments/XC-EXP-07/drill`.
5. Fill in sections 4 and 5 and propose the decision (section 6) for the engineering lead's signature.

## 4. Results

*Not run yet.* Per attempt: allowed (of 20), original intact after (of 20), median and p95 seconds. Drill: objects restored, SHA-256 mismatches, step times.

## 5. Hosts

*Not run yet.* Probe host, project region, Storage version (from `env.json`), restic version, backup provider.

## 6. Decision proposal (to complete after the run)

IDR-07 states the fallback:
- **If the app credential cannot change objects (every attempt refused, every original intact):** XC-FND-08 uses that credential with IF-04's existing no-overwrite rule (exists-check, content addressing).
- **If it can overwrite, but a bucket policy can deny update and delete:** XC-FND-08 uses a restricted credential with that policy, and IF-04 keeps the exists-check.
- **If no policy can deny delete:** blobs move to S3-compatible storage with object lock.

## 7. Sign-off

Engineering lead: *pending (after the run)*.
