"""FN-CAS-05 secondary-use permission per scan (TSK-CAS-05-B; DATA-14).

``clinical.scan_secondary_use`` is the history of each scan's permitted secondary use, one row
per change (``seq`` 1, 2, ... per scan); the highest ``seq`` is the current level. A scan with
no row is ``not_permitted`` (FS: the default level).

- ``level``: not_permitted < internal_qa < model_development < external_sharing;
- ``consent_version``: the case's consent reference (FN-CAS-04) the level relies on; required
  for every level above not_permitted (a composite foreign key to ``clinical.consent_ref``);
- ``changed_by`` / ``changed_at``: the clinic admin and the time.

The history is append-only for the application: app_rw may SELECT and INSERT, not UPDATE or
DELETE.
"""

from alembic import op

revision = "0017_scan_secondary_use"
down_revision = "0016_scan_unit"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE clinical.scan_secondary_use (
      scan_id uuid NOT NULL REFERENCES geometry.scan(id),
      seq integer NOT NULL CHECK (seq >= 1),
      case_id text NOT NULL REFERENCES clinical."case"(case_id),
      level text NOT NULL
        CHECK (level IN ('not_permitted', 'internal_qa', 'model_development', 'external_sharing')),
      consent_version integer NULL,
      changed_by uuid NOT NULL REFERENCES governance."user"(id),
      changed_at timestamptz NOT NULL,
      PRIMARY KEY (scan_id, seq),
      FOREIGN KEY (case_id, consent_version) REFERENCES clinical.consent_ref(case_id, version),
      CHECK (level = 'not_permitted' OR consent_version IS NOT NULL)
    )
    """,
    "GRANT SELECT, INSERT ON clinical.scan_secondary_use TO app_rw",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
