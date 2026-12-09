"""FN-SCN-03 scan-to-case confirmation (TSK-SCN-03-B; FR-170, R-37).

An infant scan used in the wrong case is a serious hazard (R-37). After a scan is parsed, a
technician confirms that it belongs to the case it was uploaded into, having seen the case ID,
clinic reference, file name, upload time and the mesh. Until then every downstream step
(landmarks, measurement, design) refuses the scan with CASE_ASSOC_NOT_CONFIRMED.

``geometry.scan`` gains ``case_confirmed_by`` (an account) and ``case_confirmed_at``, set
together and once.
"""

from alembic import op

revision = "0015_scan_case_confirmation"
down_revision = "0014_scan_import"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN case_confirmed_by uuid NULL REFERENCES governance."user"(id),
      ADD COLUMN case_confirmed_at timestamptz NULL,
      ADD CONSTRAINT scan_case_confirmed_together
        CHECK ((case_confirmed_by IS NULL) = (case_confirmed_at IS NULL))
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
