"""FN-IAM-06 quarterly account review (TSK-IAM-06-O; SEC-19, SD-10).

- ``governance."user".last_login_at``: set on every successful sign-in (FN-IAM-01), so a review
  snapshot can show when each account last signed in. NULL: never since this column exists.
- ``governance.account_review``: one row per review: the reviewing clinic admin, the UTC time,
  an optional comment and the snapshot of the active accounts reviewed (id, name, login, role,
  last sign-in). Immutable: app_rw has SELECT and INSERT only.
"""

from alembic import op

revision = "0027_account_review"
down_revision = "0026_cleanup_ops"
branch_labels = None
depends_on = None

STATEMENTS = [
    'ALTER TABLE governance."user" ADD COLUMN last_login_at timestamptz NULL',
    """
    CREATE TABLE governance.account_review (
      id uuid PRIMARY KEY,
      reviewed_by uuid NOT NULL REFERENCES governance."user"(id),
      reviewed_at timestamptz NOT NULL,
      comment text NULL CHECK (comment IS NULL OR char_length(comment) BETWEEN 1 AND 500),
      users jsonb NOT NULL
    )
    """,
    "CREATE INDEX account_review_at ON governance.account_review (reviewed_at DESC)",
    "GRANT SELECT, INSERT ON governance.account_review TO app_rw",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
