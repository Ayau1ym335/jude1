"""FN-CFG-03 second-person decision on a configuration version (TSK-CFG-03-B; FR-141, DEC-020).

A controlled change published while second_person_config_approval is on is stored as
``pending_approval`` (FN-CFG-02). Another technician then approves it (it becomes active) or
refuses it (it stays inactive, state ``refused``). The version row records:

- ``base_version``: the version that was active when it was published. Approval requires it
  to be still active; otherwise the pending document would silently drop the changes of a
  later publication (409 VERSION_CONFLICT).
- ``decided_by`` / ``decided_at``: who approved or refused it, and when (set together).
- ``decision_reason``: the reviewer's reason (required for a refusal, optional for approval).
"""

from alembic import op

revision = "0011_config_decision"
down_revision = "0010_config_draft"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    ALTER TABLE governance.config_version
      ADD COLUMN base_version integer NULL REFERENCES governance.config_version(version),
      ADD COLUMN decided_by uuid NULL REFERENCES governance."user"(id),
      ADD COLUMN decided_at timestamptz NULL,
      ADD COLUMN decision_reason text NULL,
      ADD CONSTRAINT config_version_decision_complete
        CHECK ((decided_by IS NULL) = (decided_at IS NULL)),
      ADD CONSTRAINT config_version_decision_reason
        CHECK (decision_reason IS NULL OR decided_by IS NOT NULL)
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
