# Runbook: quarterly account review (FN-IAM-06, TSK-IAM-06-O)

Once a quarter the clinic admin checks that every active account still belongs to a named person who still needs it (SEC-19, SD-10). The software stores the evidence. The admin makes the decisions.

## When

- At least once every quarter.
- The **Users** screen shows the days since the last review. If there has been no review, or the last one was more than **92 days** ago, it shows the banner "account review overdue".
- Also review after staff changes (someone leaves or changes role).

## Steps

1. Sign in as a clinic admin and open **Users** (`/users`).
2. Go through the list of active accounts. For each account, ask:
   - Is this a named person? Shared or generic accounts are not allowed (SEC-01).
   - Do they still work at the clinic, and do they still need this role?
   - Does the last sign-in look plausible? An account unused for a long time is a candidate for deactivation.
3. Make the changes **in the app first** (FN-IAM-05): deactivate accounts that are no longer needed and correct roles. Each change is audited.
4. In **Account review**, enter an optional comment (at most 500 characters, e.g. "Q4 2026: 1 account deactivated") and select **Record review**.
   - The system stores a snapshot of the active accounts at that moment: id, name, login, role, last sign-in (UTC), plus the reviewer and the UTC time.
   - The stored record cannot be changed or deleted.
   - The audit event `users.reviewed` {review_id, accounts} is written. Names and logins are not in the audit summary.
   - The banner disappears.
5. Print the record to sign, on the server (inside the api container):
   ```sh
   docker compose exec api jude-admin account-review-record > account-review.md
   ```
   - Without `--review`, it prints the latest review. Use `--review <id>` for an earlier one (ids are in the review history).
   - Exit codes: 0 printed, 1 `refused: no such account review`, 2 usage error.
   - The layout of the record is [templates/FN-IAM-06-record.md](templates/FN-IAM-06-record.md).
6. Fill in the "Still needed?" column and the findings, then sign and date the record.
7. File the signed record in the clinic's quality records. The file contains staff names and logins (no patient data). Keep it with the clinic's records and out of the repository and chat tools.

## Notes

- Record the review **after** making the changes, so the snapshot shows the accounts as they remain. If you find more to change afterwards, change it and record another review.
- The overdue period (92 days) comes from the functional specification (FN-IAM-06 step 3). It is not a clinic setting.
- Only clinic admins can see or record reviews. Technicians get 403.
