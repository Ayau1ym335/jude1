"""FN-AUD-04 audit log filter indexes (TSK-AUD-04-B; FR-122).

The admin's audit view filters by case, user, event type and UTC date range, newest first. The
FS names the indexes: (case_id, at_utc), (user_id) and (type). An index changes no row, so the
append-only log and its hash chain are untouched.
"""

from alembic import op

revision = "0013_audit_filter_indexes"
down_revision = "0012_consent_ref_versions"
branch_labels = None
depends_on = None

STATEMENTS = [
    "CREATE INDEX audit_event_case_at ON audit.audit_event (case_id, at_utc)",
    "CREATE INDEX audit_event_user ON audit.audit_event (user_id)",
    "CREATE INDEX audit_event_type ON audit.audit_event (type)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
