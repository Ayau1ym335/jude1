"""FN-SCN-10 scan outcome tag, the rescanned case (TSK-SCN-10-B; DATA-17, DATA-22).

``rescanned`` needs a reason category from the clinic's ``reason_categories`` (with that
configuration's version) and a link to the scan that supersedes this one in the same case:

- ``outcome_category``, ``outcome_config_version``: set exactly for ``rescanned`` (CHECK);
- ``outcome_superseding_scan_id``: the superseding scan (FK; never this scan), set exactly for
  ``rescanned``. The same case is checked by the API in the request's transaction.
"""

from alembic import op

revision = "0025_scan_outcome_rescanned"
down_revision = "0024_gate_override"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN outcome_category text NULL,
      ADD COLUMN outcome_config_version int NULL,
      ADD COLUMN outcome_superseding_scan_id uuid NULL REFERENCES geometry.scan(id),
      ADD CONSTRAINT scan_outcome_rescanned CHECK (
        (outcome_tag IS NOT DISTINCT FROM 'rescanned')
          = (outcome_category IS NOT NULL AND outcome_config_version IS NOT NULL
             AND outcome_superseding_scan_id IS NOT NULL)),
      ADD CONSTRAINT scan_outcome_not_self CHECK (outcome_superseding_scan_id <> id)
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
