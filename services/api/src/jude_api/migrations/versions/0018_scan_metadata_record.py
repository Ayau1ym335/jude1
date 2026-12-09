"""FN-SCN-09 scan metadata: explicit 'unknown' and corrections (TSK-SCN-09-B; DATA-01, FR-181).

``clinical.scan_metadata`` (baseline) holds the acquisition record of a scan: device, software,
software version, operator, acquisition date, cap, posture and attempts. Every field is either a
value or an explicit 'unknown', never empty (DATA-01):

- ``unknown_fields`` lists the fields stated unknown. A CHECK per field keeps the column NULL
  exactly when it is listed, so NULL never means "not answered"; the baseline flag
  ``acquisition_date_unknown`` is held equal to listing ``acquisition_date``.

Once the scan has a measurement set the record is locked (FR-181). A change after that is a
**correction**: ``clinical.scan_metadata_correction`` keeps one row per corrected field, linked
to the original record (``scan_id``), with the value before and after (jsonb: the value, or
the string 'unknown'), the reason, who and when. The original row is never rewritten after the
lock; the effective record is the original with the corrections applied in ``seq`` order.
Corrections are append-only for the application (SELECT, INSERT).
"""

from alembic import op

revision = "0018_scan_metadata_record"
down_revision = "0017_scan_secondary_use"
branch_labels = None
depends_on = None

FIELDS = ("device", "software", "software_version", "operator", "acquisition_date", "cap",
          "posture", "attempts")  # fmt: skip
_ARRAY = "ARRAY[" + ", ".join(f"'{f}'" for f in FIELDS) + "]::text[]"
_PER_FIELD = ",\n".join(
    f"      ADD CONSTRAINT scan_metadata_{f}_explicit"
    f" CHECK (({f} IS NULL) = ('{f}' = ANY (unknown_fields)))"
    for f in FIELDS
)

STATEMENTS = [
    f"""
    ALTER TABLE clinical.scan_metadata
      ADD COLUMN unknown_fields text[] NOT NULL,
      ADD CONSTRAINT scan_metadata_unknown_known CHECK (unknown_fields <@ {_ARRAY}),
      ADD CONSTRAINT scan_metadata_date_flag
        CHECK (acquisition_date_unknown = ('acquisition_date' = ANY (unknown_fields))),
      ADD CONSTRAINT scan_metadata_updated_by_user
        FOREIGN KEY (updated_by) REFERENCES governance."user"(id),
{_PER_FIELD}
    """,
    f"""
    CREATE TABLE clinical.scan_metadata_correction (
      scan_id uuid NOT NULL REFERENCES clinical.scan_metadata(scan_id),
      seq integer NOT NULL CHECK (seq >= 1),
      field text NOT NULL CHECK (field = ANY ({_ARRAY})),
      value_before jsonb NOT NULL,
      value_after jsonb NOT NULL,
      reason text NOT NULL CHECK (length(btrim(reason)) > 0),
      corrected_by uuid NOT NULL REFERENCES governance."user"(id),
      corrected_at timestamptz NOT NULL,
      PRIMARY KEY (scan_id, seq)
    )
    """,
    "GRANT SELECT, INSERT ON clinical.scan_metadata_correction TO app_rw",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
