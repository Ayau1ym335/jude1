"""FN-SCN-04 confirmed length unit and the scan in millimetres (TSK-SCN-04-B; FR-012, SAF-04).

The technician states the file's unit; the worker scales the parsed mesh to mm (FN-KFR-01, op
``units.to_mm`` v1). Recorded on the scan:

- ``unit`` (mm / cm / m / inch), ``unit_confirmed_by`` / ``unit_confirmed_at``: the statement,
  set together when it is made;
- ``unit_job_id``: the scaling job it queued;
- ``mm_sha``: the resulting ``scan_mm`` artifact (jude-arr/1, F_scan, mm), set by the job's
  completion together with status ``unit_confirmed``.

A scan in status ``unit_confirmed`` has a unit and an mm_sha; an mm_sha never exists without a
unit. There is no default unit (FR-012, IDR-24).
"""

from alembic import op

revision = "0016_scan_unit"
down_revision = "0015_scan_case_confirmation"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN unit text NULL CHECK (unit IN ('mm', 'cm', 'm', 'inch')),
      ADD COLUMN unit_confirmed_by uuid NULL REFERENCES governance."user"(id),
      ADD COLUMN unit_confirmed_at timestamptz NULL,
      ADD COLUMN unit_job_id uuid NULL REFERENCES ops.job(id),
      ADD COLUMN mm_sha char(64) NULL CHECK (mm_sha ~ '^[0-9a-f]{64}$'),
      ADD CONSTRAINT scan_unit_statement CHECK (
        (unit IS NULL) = (unit_confirmed_by IS NULL)
        AND (unit IS NULL) = (unit_confirmed_at IS NULL)
        AND (unit IS NULL) = (unit_job_id IS NULL)
      ),
      ADD CONSTRAINT scan_mm_needs_unit CHECK (mm_sha IS NULL OR unit IS NOT NULL),
      ADD CONSTRAINT scan_unit_confirmed_state CHECK (
        status <> 'unit_confirmed' OR (mm_sha IS NOT NULL AND import_sha IS NOT NULL)
      )
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
