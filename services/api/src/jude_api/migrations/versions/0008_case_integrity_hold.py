"""Integrity hold on a case (FN-BLB-02 error handling).

Revision ID: 0008_case_integrity_hold
Revises: 0007_design_version_states
Create Date: 2026-11-28
Task: TSK-BLB-02-A

When a case's blob is missing from storage or fails its hash check, FN-BLB-02 answers
BLOB_MISSING, records an integrity incident and sets the case read-only. These columns hold
that state:

- ``integrity_hold_at``: when the hold was set (UTC);
- ``integrity_hold_sha``: the blob that was missing.

While a hold is set, mutating actions on the case are refused with 409 CASE_INTEGRITY_HOLD
(``authz.ensure_case_writable``), as archived cases are refused with CASE_ARCHIVED. Reads stay
allowed, so the case can still be inspected. Lifting a hold is an administrative action of a
later task. The two columns are set together or not at all.
"""

from alembic import op

revision = "0008_case_integrity_hold"
down_revision = "0007_design_version_states"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE clinical."case"
          ADD COLUMN integrity_hold_at timestamptz NULL,
          ADD COLUMN integrity_hold_sha char(64) NULL
            CHECK (integrity_hold_sha ~ '^[0-9a-f]{64}$'),
          ADD CONSTRAINT case_integrity_hold_pair
            CHECK ((integrity_hold_at IS NULL) = (integrity_hold_sha IS NULL))
        """
    )


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
