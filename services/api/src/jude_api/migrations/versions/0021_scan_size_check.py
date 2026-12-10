"""FN-SCN-08 plausible head-size check of a scan (TSK-SCN-08-J; FR-012 second barrier; IDR-24).

When the scan exists in mm, the ``scan.size_check.v1`` job compares its sorted extents with the
configured plausible range; its completion stores the outcome on the scan:

- ``size_check_job_id``: the job of the current check;
- ``size_check``: {outcome within | outside | not_configured, extents_mm, range_mm when set,
  config_version}. A warning or a notice, never a block.
"""

from alembic import op

revision = "0021_scan_size_check"
down_revision = "0020_scan_integrity"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN size_check_job_id uuid NULL REFERENCES ops.job(id),
      ADD COLUMN size_check jsonb NULL,
      ADD CONSTRAINT scan_size_check_job CHECK (size_check IS NULL OR size_check_job_id IS NOT NULL)
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
