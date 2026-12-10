"""FN-ANA-05 supersession of anatomy-derived objects (TSK-ANA-05-J; SAF-08, FR-046).

An upstream change (a cleanup change regenerating scan_prepared, a landmark change, a frame
recomputation) supersedes everything built on it, in the same transaction (FN-ANA-05 as amended
2026-12-10). Landmark sets, frames and measurement sets get the record of that:

- ``superseded_at``: when;
- ``superseded_by``: the upstream change, {type, id};
- ``superseded_reason``: cleanup_changed | landmark_changed | frame_recomputed.

The three are set together or not at all, and once set they are final (a trigger refuses any
later change of them). Design versions use their status (``superseded``, FN-REV-06).
"""

from alembic import op

revision = "0022_supersession"
down_revision = "0021_scan_size_check"
branch_labels = None
depends_on = None

TABLES = ("geometry.landmark_set", "geometry.frame", "geometry.measurement_set")
REASONS = "('cleanup_changed', 'landmark_changed', 'frame_recomputed')"

STATEMENTS = [
    *(
        f"""
        ALTER TABLE {t}
          ADD COLUMN superseded_at timestamptz NULL,
          ADD COLUMN superseded_by jsonb NULL,
          ADD COLUMN superseded_reason text NULL CHECK (superseded_reason IN {REASONS}),
          ADD CONSTRAINT {t.split(".")[1]}_superseded_together CHECK (
            (superseded_at IS NULL) = (superseded_by IS NULL)
            AND (superseded_at IS NULL) = (superseded_reason IS NULL))
        """
        for t in TABLES
    ),
    """
    CREATE FUNCTION geometry.supersession_is_final() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF OLD.superseded_at IS NOT NULL AND (
           NEW.superseded_at IS DISTINCT FROM OLD.superseded_at
           OR NEW.superseded_by IS DISTINCT FROM OLD.superseded_by
           OR NEW.superseded_reason IS DISTINCT FROM OLD.superseded_reason) THEN
        RAISE EXCEPTION 'ILLEGAL_STATE: a supersession is final' USING ERRCODE = 'P0001';
      END IF;
      RETURN NEW;
    END $$
    """,
    *(
        f"""
        CREATE TRIGGER {t.split(".")[1]}_supersession_final BEFORE UPDATE ON {t}
          FOR EACH ROW EXECUTE FUNCTION geometry.supersession_is_final()
        """
        for t in TABLES
    ),
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
