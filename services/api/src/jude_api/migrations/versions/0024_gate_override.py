"""FN-SCN-07 override of a quality-gate warning, and the scan's outcome tag (TSK-SCN-07-B;
SAF-05, DATA-22, DATA-17, FR-014).

- ``geometry.gate_override``: one row per overridden gate evaluation (the warning of the scan's
  ``gate_job_id`` at the time): the metrics acknowledged, the technician's reason (at least 10
  characters, FS) and its category from the clinic's ``reason_categories``, with that
  configuration's version, who and when. Immutable: app_rw has SELECT and INSERT only. A newer
  gate evaluation is not covered by an older override.
- ``geometry.scan.outcome_tag`` (DATA-17): ``accepted``, ``accepted_with_override`` or
  ``rescanned``, with who and when. An override sets ``accepted_with_override``; FN-SCN-10 sets
  the others.
"""

from alembic import op

revision = "0024_gate_override"
down_revision = "0023_scan_quality_gate"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE geometry.gate_override (
      id uuid PRIMARY KEY,
      scan_id uuid NOT NULL REFERENCES geometry.scan(id),
      gate_job_id uuid NOT NULL REFERENCES ops.job(id),
      metrics text[] NOT NULL CHECK (cardinality(metrics) >= 1),
      reason text NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 10 AND 500),
      category text NOT NULL CHECK (category <> ''),
      config_version int NOT NULL,
      created_by uuid NOT NULL REFERENCES governance."user"(id),
      created_at timestamptz NOT NULL,
      UNIQUE (gate_job_id)
    )
    """,
    "CREATE INDEX gate_override_scan ON geometry.gate_override (scan_id)",
    "GRANT SELECT, INSERT ON geometry.gate_override TO app_rw",
    """
    ALTER TABLE geometry.scan
      ADD COLUMN outcome_tag text NULL
        CHECK (outcome_tag IN ('accepted', 'accepted_with_override', 'rescanned')),
      ADD COLUMN outcome_tagged_by uuid NULL REFERENCES governance."user"(id),
      ADD COLUMN outcome_tagged_at timestamptz NULL,
      ADD CONSTRAINT scan_outcome_tag_who CHECK (
        (outcome_tag IS NULL) = (outcome_tagged_by IS NULL)
        AND (outcome_tag IS NULL) = (outcome_tagged_at IS NULL))
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
