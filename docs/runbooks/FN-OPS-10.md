# Runbook: privacy inspection evidence pack (FN-OPS-10, TSK-OPS-10-O)

Real scans may only be uploaded after the VER-22 privacy inspection is recorded (SEC-17, STK-06). This runbook prepares the evidence pack for that inspection.

The inspection itself is done by a privacy specialist (XC-PLT-01, external gate EXT-01). Engineering only prepares the pack. Engineering does not mark controls as passed and does not enable real patient data.

## Controls in the pack

| Control | What is inspected                            | Evidence                                                                          |
| ------- | -------------------------------------------- | --------------------------------------------------------------------------------- |
| SEC-04  | Encrypted transport                          | TLS scan of the deployment                                                        |
| SEC-10  | Data location (residency)                    | Deployment record; decision record DR-2026-11-12                                  |
| SEC-11  | Retention and erasure procedure              | Erasure run on a test case; backup purge record; tests carrying TC-SEC-11; CI run |
| SEC-12  | Consent reference before upload              | Tests carrying TC-SEC-12; CI run                                                  |
| SEC-13  | Encryption at rest                           | Deployment record; backup encryption; tests carrying TC-SEC-13; CI run            |
| SEC-14  | Incident and breach handling                 | Approved incident procedure; tabletop exercise record                             |
| SEC-17  | Real-patient-data gate                       | Tests carrying TC-SEC-17; CI run                                                  |
| SEC-18  | Scans treated as pseudonymised personal data | DR-2026-11-12; tests carrying TC-SEC-18, TC-SEC-15, TC-SEC-16; CI run             |

The pack quotes each pass criterion from the SRS word for word. A unit test checks this.

## Before you start

- The deployment to inspect (staging or pilot) is running the commit you will name, and that commit's CI run is green in every stage.
- `real_patient_data_enabled` is **false** on that deployment. Only synthetic test data is present.
- The documents exist and you know their references: the deployment record (XC-FND-07/08), DR-2026-11-12, the TLS scan, the erasure and backup-purge records of a test case (FN-CAS-08, FN-OPS-05), the approved incident procedure, and the tabletop exercise record.

## Steps

1. Check out the deployed commit (the full 40-character hash):
   ```sh
   git checkout <commit>
   ```
2. Copy [templates/FN-OPS-10-evidence.json](templates/FN-OPS-10-evidence.json) to a working folder **outside the repository** and fill it in:
   - `deployment`: the environment name, e.g. `staging`.
   - `commit`: the deployed commit.
   - `ci_run`: the CI run URL or ID.
   - `evidence`: one reference per document (a document ID, a path in the clinic's records, or a URL).
   - Use references only. Never paste a document's contents, credentials or any patient data into the manifest.
   - Leave a field empty if the document does not exist yet. It will be shown as MISSING.
3. Generate the pack:
   ```sh
   uv run --frozen python scripts/ops/privacy_inspection.py --manifest <folder>/evidence.json > <folder>/ver22-pack.md
   ```
   - Exit 0: every evidence item is present.
   - Exit 1: some evidence is MISSING. The pack is still written, and standard error gives the count. Supply what is missing and generate again.
   - Exit 2: the manifest is invalid (`refused: …`), for example an unknown field, a short commit, or a reference that is multi-line or longer than 300 characters.
   - The tests carrying each test-case ID are found in the checked-out code. The "Scanned commit" field must equal the deployed commit, or it is MISSING.
4. Hand the pack and the referenced documents to the privacy specialist.
5. The specialist inspects each control on the deployment and marks it **pass** or **fail**, with notes.
   - **Any fail, unmarked control or MISSING item means the inspection fails.** `real_patient_data_enabled` stays false. Fix the finding, generate a new pack and inspect again.
6. When every control passes, the specialist signs, dates and gives the record an ID.
7. File the signed record in the clinic's quality records with the unchanged pack. Its last line, `Pack SHA-256`, identifies the generated pack.
8. Only after step 7: the clinic admin publishes a configuration with `privacy_records.ver22_record_id` (and `decision_record_id`) and `real_patient_data_enabled = true` (FN-CFG-08, FN-CFG-02). The publish is audited. Without both record IDs it is refused (`PRIVACY_RECORD_REQUIRED`).

## Notes

- The pack contains references, test file paths and commit hashes. It contains no patient data and no secrets.
- Generate a new pack whenever the deployed commit changes before the inspection.
