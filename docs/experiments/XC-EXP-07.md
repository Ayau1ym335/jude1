# XC-EXP-07 — X-07 Supabase Storage immutability and backup/restore

| Field               | Value                                                                                                                                                                                                                                  |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Task                | XC-EXP-07 (X-07): evidence for TD-13, TQ-03, MA-05                                                                                                                                                                                     |
| Requirements        | SEC-08, FR-011, SEC-11                                                                                                                                                                                                                 |
| Decision it informs | IDR-07 (deployment and backup), and through it XC-FND-08 (the Supabase blob store, IF-04)                                                                                                                                              |
| Status              | **Run on 2026-12-22; decision (section 6) signed off on 2026-12-22.** Run on a scratch project and an R2 bucket the product owner created for X-07. The project in the local `.env.supabase` was not used (product owner, 2026-12-18). |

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

- **`backup_drill.sh OUT_DIR`:** exports the scratch bucket, backs it up with restic (encrypted) to `RESTIC_REPOSITORY` at another provider, restores the exported folder from the latest snapshot, and checks that the restored files are byte for byte the exported ones (SHA-256). It writes `drill.csv` with the time of each step.

**Safety.** Nothing has a default. The probe refuses to start:

- without all of `X07_URL`, `X07_APP_KEY`, `X07_ADMIN_KEY`, `X07_BUCKET`, `X07_RUNS`;
- without `X07_CONFIRM` set to exactly `scratch project, synthetic data only`;
- if `X07_URL` is not https;
- if `X07_URL` equals `SUPABASE_URL`, the configured project.

## 3. Protocol

1. Create a scratch Supabase project in the region intended for production (IDR-07), and a private bucket `x07` in it.
2. Give the probe the credential the API will use for Storage. Run 20 times: `X07_RUNS=20 … probe.py immutability docs/experiments/XC-EXP-07/run1`.
3. If the credential is the project's service key: record that it bypasses row-level security. Repeat step 2 with a restricted credential whose Storage policies allow only INSERT and SELECT on the bucket, as `run2`.
4. Install restic. Create a repository at another provider or account, then run `backup_drill.sh <scratch folder>` and keep its `drill.csv` in `docs/experiments/XC-EXP-07/drill/` (the export and restore folders hold the objects and are not committed).
5. Fill in sections 4 and 5 and propose the decision (section 6) for the engineering lead's signature.

## 4. Results

Run on 2026-12-22 against a scratch project the product owner created for X-07. All objects were synthetic. Raw data: `XC-EXP-07/run1/` and `XC-EXP-07/run2/` (`results.csv`, `summary.json`, `env.json`) and `XC-EXP-07/drill/drill.csv`.

### Run 1: the project's secret key (bypasses row-level security)

| Attempt                      | Allowed (2xx) | Original intact after | Median s | p95 s |
| ---------------------------- | ------------- | --------------------- | -------- | ----- |
| upload again, no upsert      | 0/20          | 20/20                 | 1.05     | 1.61  |
| upload with `x-upsert: true` | 20/20         | **0/20**              | 1.70     | 2.02  |
| PUT update                   | 20/20         | **0/20**              | 1.38     | 2.14  |
| move                         | 20/20         | **0/20**              | 0.98     | 1.50  |
| copy onto the key            | 0/20          | 20/20                 | 0.81     | 1.43  |
| delete one                   | 20/20         | **0/20**              | 1.15     | 1.44  |
| batch delete by prefix       | 20/20         | **0/20**              | 0.82     | 1.40  |

Verdict: **the secret key can change stored objects.** A plain re-upload and a copy onto an existing key are refused (400). Upsert, PUT, move and both kinds of delete succeed.

### Run 2: a restricted credential

The credential is the access token (role `authenticated`) of a dedicated probe user. Storage policies on `storage.objects` allow only:

```sql
create policy "x07 insert" on storage.objects for insert to authenticated with check (bucket_id = 'x07');
create policy "x07 select" on storage.objects for select to authenticated using (bucket_id = 'x07');
```

There is no UPDATE or DELETE policy. The publishable key goes in `apikey`, the token in `Authorization`.

| Attempt                      | Allowed (2xx) | Original intact after | Median s | p95 s |
| ---------------------------- | ------------- | --------------------- | -------- | ----- |
| upload again, no upsert      | 0/20          | 20/20                 | 0.99     | 1.94  |
| upload with `x-upsert: true` | 0/20          | 20/20                 | 0.93     | 1.48  |
| PUT update                   | 0/20          | 20/20                 | 1.13     | 1.64  |
| move                         | 0/20          | 20/20                 | 0.91     | 1.42  |
| copy onto the key            | 0/20          | 20/20                 | 1.06     | 1.57  |
| delete one                   | 0/20          | 20/20                 | 0.91     | 1.66  |
| batch delete by prefix       | 20/20 (`[]`)  | 20/20                 | 0.91     | 1.50  |

Verdict: **the restricted credential cannot change stored objects.** Every original was intact after every attempt (140/140). The batch delete answers 200 with an empty list: row-level security filters the rows, so nothing is deleted. A manual check confirmed this. Integrity is therefore judged by the stored bytes, read with the admin key, not by the HTTP status.

### Backup and restore drill

Exported the whole scratch bucket after both runs (admin key), backed it up with restic to Cloudflare R2, restored the latest snapshot, and compared:

| Step                                                        | Seconds | Result                                                |
| ----------------------------------------------------------- | ------- | ----------------------------------------------------- |
| export (262 objects, 16.25 MiB, sequential HTTPS downloads) | 414.1   | ok                                                    |
| restic backup to R2                                         | 7.3     | ok                                                    |
| restic restore from R2                                      | 6.2     | ok                                                    |
| verify                                                      | —       | **262 exported, 262 restored, 0 differing** (SHA-256) |

220 of the 262 objects still match their content address. The other 42 are the 40 objects run 1 overwrote on purpose (upsert and PUT) and 2 manual check objects; the backup restored them exactly as stored.

Verdict: **the encrypted restic backup at another provider restores the bucket byte for byte.** The export dominates the time and scales with the object count; restic itself took seconds.

### Changes to the harness made during the run

- `X07_APP_APIKEY`: a user's access token is a JWT, not an API key, so it is sent with the publishable key as `apikey`.
- `X07_LABEL`: mixed into the synthetic bytes, so run 2 stores fresh objects rather than run 1's content addresses.
- The intactness check reads with the admin key, so a SELECT policy cannot hide a change.
- The verdict is decided by the bytes, not the status (the batch-delete `200 []` case above). The `summarise` subcommand recomputes `summary.json`.
- Export:
  - retries reads when there is no answer (a connection reset was seen once);
  - stops if an object cannot be read;
  - skips folder entries.
- Drill:
  - compares the restore with the export (SHA-256 multiset) rather than with the object names, because the probe overwrites some objects on purpose;
  - restores only the exported folder, since on Windows restic cannot set the timestamps of `C:\Users`;
  - uses `awk` for timings instead of `bc`.

## 5. Hosts

| Item             | Value                                                                                                                                                                                                          |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Probe host       | Windows 11 (10.0.26300), Python 3.14.3 (run 1) and 3.12.3 (run 2), at the product owner's site                                                                                                                 |
| Supabase Storage | `1.112.1` (from `env.json`)                                                                                                                                                                                    |
| Project region   | ap-northeast-1, Northeast Asia (Tokyo), as stated by the product owner. IDR-07 requires the container host in the same region as the Supabase project; data residency (LQ-03) is deferred by the owner (OD-07) |
| restic           | 0.20.0 (windows/amd64)                                                                                                                                                                                         |
| Backup target    | Cloudflare R2, bucket `backup-drill` (another provider than Supabase), restic repository encrypted with a random password kept outside the repository                                                          |

## 6. Decision proposal (for the engineering lead)

The results match the second case of the IDR-07 fallback: **the secret key can overwrite and delete, but bucket policies deny update and delete to a restricted credential.**

Proposed for XC-FND-08:

1. **The app never holds the secret key for Storage.** The API's Storage credential is a dedicated Supabase Auth account per environment (e.g. `jude-blob-writer`). Its access token is renewed by the API, which keeps the account's refresh token or password as a secret.
2. **Policies on each of the five buckets** (`scans`, `artifacts`, `prescriptions`, `exports`, `reports`) allow **INSERT and SELECT only**, to that account: `to authenticated` with a check on `auth.uid()`, not to every signed-in user. Nothing allows UPDATE or DELETE.
3. **IF-04 keeps its own no-overwrite rule:** content addressing plus an exists-check before PUT, no upsert. Defence in depth: even the secret key refuses a re-upload without upsert.
4. **The secret key is used only by the operator procedures** that may delete: privileged purge for erasure (FN-BLB-04) and the backup export. It never reaches the API or worker images.
5. **Backups:** a separate encrypted restic backup to another provider (R2 tested) restored the bucket byte for byte (see the drill). OPS-05 schedules it daily.
6. **Rejected:** moving blobs to S3 with object lock. It isn't needed while the policy holds.

A test in XC-FND-08 repeats the run 2 attempts against the adapter's credential (IT-IF04-contract: overwrite and delete attempts fail).

## 7. Sign-off

Signed off on 2026-12-22 by the engineering lead (Ayau1ym335), in the development session: the decision proposed in section 6 is accepted for XC-FND-08.
