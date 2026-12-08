"""FN-CAS-04 consent reference versions (TSK-CAS-04-B; SEC-12, DATA-14).

The consent document stays outside Jude; Jude keeps its reference as evidence of the lawful
basis before any scan upload (SEC-12). Every change is a new version, and the history is kept.
``clinical.consent_ref`` becomes:

- ``version``: 1, 2, ... per case (unique); the highest is the current reference;
- ``reference``: the document ID (the API limits it to 64 characters);
- ``document_date``: the date on the consent document;
- ``scopes``: a non-empty set of {care, internal_qa, model_development, external_sharing},
  without repetition. ``care`` is what makes a case eligible for scan upload. It replaces the
  single ``scope`` text of the baseline, whose values were never defined.

The table had no API writer before this task, so the reshaping assumes no rows.
"""

from alembic import op

revision = "0012_consent_ref_versions"
down_revision = "0011_config_decision"
branch_labels = None
depends_on = None

SCOPES = ("care", "internal_qa", "model_development", "external_sharing")
_ARRAY = "ARRAY[" + ", ".join(f"'{s}'" for s in SCOPES) + "]::text[]"

STATEMENTS = [
    "ALTER TABLE clinical.consent_ref DROP COLUMN scope",
    f"""
    ALTER TABLE clinical.consent_ref
      ADD COLUMN version integer NOT NULL CHECK (version >= 1),
      ADD COLUMN document_date date NOT NULL,
      ADD COLUMN scopes text[] NOT NULL,
      ADD CONSTRAINT consent_ref_version_unique UNIQUE (case_id, version),
      ADD CONSTRAINT consent_ref_scopes_known CHECK (scopes <@ {_ARRAY}),
      ADD CONSTRAINT consent_ref_scopes_present CHECK (cardinality(scopes) >= 1)
    """,
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations: write a new migration instead")
