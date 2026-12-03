"""FN-CFG-07 stub for the walking skeleton (XC-WSK-01, IDR-31): test-only work is never released.

An export whose approval was given under a test_only configuration version can be recorded
(the skeleton proves the export path), but it can never be released to production: a
``released`` row under such an approval is refused by the database itself, whatever the
caller. The refusal names TEST_ONLY_VALUE.
"""

from alembic import op

revision = "0009_test_only_release_guard"
down_revision = "0008_case_integrity_hold"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE FUNCTION governance.export_test_only_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, governance AS $$
    BEGIN
      IF NEW.released AND EXISTS (
        SELECT 1 FROM governance.approval a
          JOIN governance.config_version c ON c.version = a.config_version
         WHERE a.id = NEW.approval_id AND c.test_only
      ) THEN
        RAISE EXCEPTION 'TEST_ONLY_VALUE: export % is under a test_only configuration', NEW.id;
      END IF;
      RETURN NEW;
    END
    $$
    """,
    "REVOKE ALL ON FUNCTION governance.export_test_only_guard() FROM PUBLIC",
    """
    CREATE TRIGGER export_test_only_guard BEFORE INSERT OR UPDATE ON governance.export
      FOR EACH ROW EXECUTE FUNCTION governance.export_test_only_guard()
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
