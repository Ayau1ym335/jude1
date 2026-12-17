"""FN-SCN-06 quality gate of a scan (TSK-SCN-06-J; FR-014, UR-08).

When the integrity report exists, the ``scan.gate.v1`` job compares its metrics with the clinic's
configured ``quality_gate``; its completion stores the result on the scan:

- ``gate_job_id``: the job of the current evaluation;
- ``gate_result``: {overall pass | warn | block, per_metric[{metric, value, threshold, action,
  result}], config_version}, or {outcome failed, reason_code} (CONFIG_NOT_SET while unset).
"""

from alembic import op

revision = "0023_scan_quality_gate"
down_revision = "0022_supersession"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN gate_job_id uuid NULL REFERENCES ops.job(id),
      ADD COLUMN gate_result jsonb NULL,
      ADD CONSTRAINT scan_gate_job CHECK (gate_result IS NULL OR gate_job_id IS NOT NULL)
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
