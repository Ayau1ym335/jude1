"""FN-CFG-07 production configuration safety: the database knows its environment
(TSK-CFG-07-J; FR-140, FR-014, FR-172).

- ``governance.deployment``: one row, the environment this database serves (``production`` or
  ``test``), recorded by the first service that starts against it (the API at start-up, from
  JUDE_ENVIRONMENT; there is no default). It is never changed: app_rw has SELECT and INSERT
  only, and a database that was production stays production.
- **Production refuses test_only configuration.** A trigger on ``governance.config_version``
  refuses any row with ``test_only`` once the deployment is production, and recording
  production is refused while a test_only version exists. Both raise SQLSTATE P0001 with the
  prefix CONFIG_TEST_VALUE_IN_PROD. The start-up checks (API and worker) refuse to run in the
  same situation, so a test fixture value can neither be stored in nor served from production.
- The worker reads the configuration for its start-up check and the readiness report
  (``jude-config-check``): worker_rw gets SELECT on the two tables, nothing else in governance.
"""

from alembic import op

revision = "0019_deployment_environment"
down_revision = "0018_scan_metadata_record"
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE governance.deployment (
      singleton boolean PRIMARY KEY CHECK (singleton),
      environment text NOT NULL CHECK (environment IN ('production', 'test')),
      recorded_at timestamptz NOT NULL
    )
    """,
    """
    CREATE FUNCTION governance.refuse_test_only_in_production() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.test_only AND EXISTS (
           SELECT 1 FROM governance.deployment WHERE environment = 'production') THEN
        RAISE EXCEPTION 'CONFIG_TEST_VALUE_IN_PROD: config version % is test_only', NEW.version
          USING ERRCODE = 'P0001';
      END IF;
      RETURN NEW;
    END $$
    """,
    """
    CREATE TRIGGER config_version_no_test_only_in_production
      BEFORE INSERT OR UPDATE ON governance.config_version
      FOR EACH ROW EXECUTE FUNCTION governance.refuse_test_only_in_production()
    """,
    """
    CREATE FUNCTION governance.refuse_production_with_test_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.environment = 'production' AND EXISTS (
           SELECT 1 FROM governance.config_version WHERE test_only) THEN
        RAISE EXCEPTION 'CONFIG_TEST_VALUE_IN_PROD: test_only configuration present'
          USING ERRCODE = 'P0001';
      END IF;
      RETURN NEW;
    END $$
    """,
    """
    CREATE TRIGGER deployment_production_without_test_only
      BEFORE INSERT ON governance.deployment
      FOR EACH ROW EXECUTE FUNCTION governance.refuse_production_with_test_only()
    """,
    "GRANT SELECT, INSERT ON governance.deployment TO app_rw",
    "GRANT USAGE ON SCHEMA governance TO worker_rw",
    "GRANT SELECT ON governance.config_version, governance.deployment TO worker_rw",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
