"""FN-CFG-01 configuration draft (TSK-CFG-01-B; DS-16, INV-12).

Published configuration versions (``governance.config_version``) are immutable records with a
publisher. The draft the technician edits before publication (FN-CFG-02) is a separate row:

- **one open draft** at a time (unique index on a constant);
- ``base_version``: the active version it was copied from, or NULL for an empty draft;
- ``document``: a whole config/1 document, validated by the API on every edit;
- ``revision``: increases with every edit; it is the draft's ETag for If-Match (FN-API-01).

Draft edits are not audited individually; publication is (FN-CFG-01 step 4). The API role may
delete the draft, because publication or discard removes it.
"""

from alembic import op

revision = "0010_config_draft"
down_revision = "0009_test_only_release_guard"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE governance.config_draft (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      base_version integer NULL REFERENCES governance.config_version(version),
      document jsonb NOT NULL,
      revision integer NOT NULL CHECK (revision >= 1),
      created_by uuid NOT NULL REFERENCES governance."user"(id),
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_by uuid NOT NULL REFERENCES governance."user"(id),
      updated_at timestamptz NOT NULL DEFAULT now(),
      CHECK (document ->> 'schema' = 'config/1')
    )
    """,
    "CREATE UNIQUE INDEX config_draft_one_open ON governance.config_draft ((true))",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON governance.config_draft TO app_rw",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
