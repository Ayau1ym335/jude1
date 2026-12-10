"""FN-SCN-05 integrity report of a scan (TSK-SCN-05-J; FR-013, FR-171).

When the scan exists in mm (FN-SCN-04) the ``scan.integrity.v1`` job measures it (FN-KVL-01..06);
its completion stores the outcome on the scan:

- ``integrity_job_id``: the job of the current report;
- ``integrity_report``: the metrics (counts, longest loop, bounding box, orientation ...), with
  the kernel version, when the job succeeded;
- ``integrity_reason``: the catalogued code when it failed (SELF_INTERSECTION_TIMEOUT,
  PARAM_NOT_SET ...): a refused report is never stored as zeros.

A report and a reason never coexist, and both need the job.
"""

from alembic import op

revision = "0020_scan_integrity"
down_revision = "0019_deployment_environment"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN integrity_job_id uuid NULL REFERENCES ops.job(id),
      ADD COLUMN integrity_report jsonb NULL,
      ADD COLUMN integrity_reason text NULL CHECK (integrity_reason ~ '^[A-Z][A-Z0-9_]{1,63}$'),
      ADD CONSTRAINT scan_integrity_outcome CHECK (
        NOT (integrity_report IS NOT NULL AND integrity_reason IS NOT NULL)
        AND ((integrity_report IS NULL AND integrity_reason IS NULL)
             OR integrity_job_id IS NOT NULL)
      )
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
