# VER-22 privacy inspection record (FN-OPS-10)

<!-- Template. scripts/ops/privacy_inspection.py prints this layout with the evidence filled in
     (docs/runbooks/FN-OPS-10.md). Do not fill this file by hand: generate the pack, so that
     the test evidence is found in the deployed code and the pack carries its SHA-256. A unit
     test keeps the headings in step with the generator. -->

| Field             | Value                                            |
| ----------------- | ------------------------------------------------ |
| Record ID         | (assigned by the privacy specialist at sign-off) |
| Deployment        | <deployment name>                                |
| Deployed commit   | <40-character git commit>                        |
| Scanned commit    | <commit of the scanned checkout>                 |
| Generated (UTC)   | <YYYY-MM-DD HH:MM>                               |
| Evidence complete | <yes, or: no: N item(s) MISSING>                 |

## Controls

### SEC-04: Encrypted transport

Pass criterion (SRS): <quoted from the SRS>

| Evidence   | Reference   | Status               |
| ---------- | ----------- | -------------------- |
| <evidence> | <reference> | <present or MISSING> |

Inspector: [ ] pass [ ] fail Notes:

### SEC-10: Data location (residency)

### SEC-11: Retention and erasure procedure

### SEC-12: Consent reference before upload

### SEC-13: Encryption at rest

### SEC-14: Incident and breach handling

### SEC-17: Real-patient-data gate

### SEC-18: Scans treated as pseudonymised personal data

(each control: pass criterion, evidence table, inspector's mark, as for SEC-04)

## Result and sign-off

- Any control marked fail, unmarked, or with MISSING evidence: the inspection fails and real_patient_data_enabled stays false (SEC-17).
- Every control marked pass: the privacy specialist signs and assigns the record ID. The clinic admin enters it as privacy_records.ver22_record_id together with decision_record_id (FN-CFG-08). The change is audited (STK-06).

Record ID:

Privacy specialist (name, signature, date):

Pack SHA-256 (all lines above): <digest>
