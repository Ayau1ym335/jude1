# Account review record (FN-IAM-06, SEC-19)

<!-- Template. `jude-admin account-review-record` prints this layout filled with a stored review
     (docs/runbooks/FN-IAM-06.md). Keep the headings in step with render_record in
     services/api/src/jude_api/domain/iam/review.py; a unit test compares them. -->

| Field           | Value                  |
| --------------- | ---------------------- |
| Review id       | <uuid>                 |
| Recorded at     | <YYYY-MM-DD HH:MM UTC> |
| Reviewer        | <name> (<user id>)     |
| Comment         | <comment, or empty>    |
| Active accounts | <count>                |

## Active accounts at the time of the review

| Login   | Name   | Role   | Last sign-in (UTC)           | Still needed? (yes / no, action) |
| ------- | ------ | ------ | ---------------------------- | -------------------------------- |
| <login> | <name> | <role> | <ISO time, or none recorded> |                                  |

## Findings and actions

Accounts to deactivate or change, and when it was done (in the app, FN-IAM-05):

-

## Sign-off

Clinic admin (name, signature, date):
