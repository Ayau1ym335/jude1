"""FN-SCN-11 cleanup operations of a scan (TSK-SCN-11-B; FR-020, FR-021, FR-022, FR-023,
DATA-16).

- ``geometry.cleanup_op``: the scan's recorded cleanup ops (DS-04 shape), one row per op in seq
  order: type, op_version, params (a remove_faces op keeps its removed face ids, DATA-16), the
  enabled flag, an undo mark (undone ops stay recorded and are left out of the chain), and the
  status of its last replay (pending, ok, skipped, rejected, failed, not_run) with reason and
  report. Rows are never deleted: app_rw has no DELETE.
- ``geometry.scan``: ``cleanup_job_id`` (the current replay), ``prepared_sha`` (the
  scan_prepared artifact, or scan_mm itself while no op is enabled), ``cleanup_reason`` (the
  code that stopped the last replay; the previous scan_prepared is kept).
"""

from alembic import op

revision = "0026_cleanup_ops"
down_revision = "0025_scan_outcome_rescanned"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE geometry.cleanup_op (
      scan_id uuid NOT NULL REFERENCES geometry.scan(id),
      seq integer NOT NULL CHECK (seq >= 1),
      type text NOT NULL CHECK (type IN ('cleanup.remove_faces', 'cleanup.fill_holes',
                                         'cleanup.decimate')),
      op_version integer NOT NULL CHECK (op_version >= 1),
      params jsonb NOT NULL,
      enabled boolean NOT NULL,
      undone_by uuid NULL REFERENCES governance."user"(id),
      undone_at timestamptz NULL,
      status text NOT NULL CHECK (status IN ('pending', 'ok', 'skipped', 'rejected', 'failed',
                                             'not_run')),
      reason_code text NULL,
      report jsonb NULL,
      created_by uuid NOT NULL REFERENCES governance."user"(id),
      created_at timestamptz NOT NULL,
      PRIMARY KEY (scan_id, seq),
      CHECK ((undone_by IS NULL) = (undone_at IS NULL))
    )
    """,
    "GRANT SELECT, INSERT ON geometry.cleanup_op TO app_rw",
    "GRANT UPDATE (enabled, undone_by, undone_at, status, reason_code, report)"
    " ON geometry.cleanup_op TO app_rw",
    """
    ALTER TABLE geometry.scan
      ADD COLUMN cleanup_job_id uuid NULL REFERENCES ops.job(id),
      ADD COLUMN prepared_sha char(64) NULL,
      ADD COLUMN cleanup_reason text NULL
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
