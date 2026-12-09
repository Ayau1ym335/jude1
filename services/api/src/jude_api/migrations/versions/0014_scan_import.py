"""FN-SCN-02 scan import outcome (TSK-SCN-02-J; FR-010, FR-015, INT-01..03, SEC-07).

The parse job turns an uploaded scan into an indexed triangle mesh. Its outcome is recorded on
the scan:

- ``status`` goes from ``uploaded`` to ``parsed`` or ``rejected``;
- ``import_sha``: the parsed mesh (jude-arr/1, in the file's units, F_file), an artifact of
  kind ``scan_original`` whose parent is the uploaded file;
- ``file_format``: what FN-KIO-01 detected from the content (never the file name);
- ``import_report``: counts, triangulated polygons, merged vertices and the notices about
  ignored attributes (textures, colours, normals ...);
- ``reject_reason``: the catalogued code when the file was refused (FILE_UNREADABLE,
  FILE_EMPTY, FACE_LIMIT, NON_FINITE_COORDINATES ...).

A parsed scan has an import_sha and no reason; a rejected one has a reason and no import_sha.
"""

from alembic import op

revision = "0014_scan_import"
down_revision = "0013_audit_filter_indexes"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE geometry.scan
      ADD COLUMN import_sha char(64) NULL CHECK (import_sha ~ '^[0-9a-f]{64}$'),
      ADD COLUMN file_format text NULL,
      ADD COLUMN import_report jsonb NULL,
      ADD COLUMN reject_reason text NULL CHECK (reject_reason ~ '^[A-Z][A-Z0-9_]{1,63}$'),
      ADD CONSTRAINT scan_import_outcome CHECK (
        (status <> 'parsed' OR (import_sha IS NOT NULL AND reject_reason IS NULL))
        AND (status <> 'rejected' OR (reject_reason IS NOT NULL AND import_sha IS NULL))
      )
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
