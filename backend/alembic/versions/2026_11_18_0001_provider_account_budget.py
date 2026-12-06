"""Account-wide provider reservations and append-only run recovery audit."""

from alembic import op

revision = "j4e5f6g7h8i9"
down_revision = "i3d4e5f6g7h8"
branch_labels = None
depends_on = None
TABLES = (
    "provider_accounts",
    "provider_credentials",
    "provider_budget_policies",
    "provider_requests",
    "provider_request_outcomes",
    "industry_run_events",
)


def upgrade() -> None:
    statements = (
        """CREATE TABLE provider_accounts(account_ref varchar(64) PRIMARY KEY,
             created_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
        """CREATE TABLE provider_credentials(token_hash varchar(64) PRIMARY KEY,
             account_ref varchar(64) NOT NULL REFERENCES provider_accounts(account_ref))""",
        """CREATE TABLE provider_budget_policies(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
             account_ref varchar(64) NOT NULL REFERENCES provider_accounts(account_ref),
             daily_limit integer NOT NULL CHECK(daily_limit BETWEEN 1 AND 100000),
             minute_limit integer NOT NULL CHECK(minute_limit BETWEEN 1 AND 10000),
             valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL,
             approved_by varchar(128) NOT NULL, manifest_hash varchar(64) NOT NULL,
             created_at timestamptz NOT NULL DEFAULT clock_timestamp(), CHECK(valid_until>valid_from))""",
        """CREATE TABLE provider_requests(id uuid PRIMARY KEY,
             account_ref varchar(64) NOT NULL REFERENCES provider_accounts(account_ref),
             policy_id bigint NOT NULL REFERENCES provider_budget_policies(id),
             endpoint varchar(64) NOT NULL, params_hash varchar(64) NOT NULL,
             run_id uuid REFERENCES industry_collection_runs(id), slot varchar(128),
             retry_of uuid REFERENCES provider_requests(id),
             reserved_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
        """CREATE INDEX ix_provider_request_usage ON provider_requests(account_ref,reserved_at)""",
        """CREATE INDEX ix_provider_request_run ON provider_requests(run_id,slot)""",
        """CREATE TABLE provider_request_outcomes(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
             request_id uuid NOT NULL REFERENCES provider_requests(id),
             status varchar(16) NOT NULL CHECK(status IN ('completed','failed','unknown')),
             category varchar(64) NOT NULL, receipt_ref varchar(64),
             observed_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(request_id,status))""",
        """CREATE TABLE industry_run_events(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
             run_id uuid NOT NULL REFERENCES industry_collection_runs(id), fencing_token bigint NOT NULL,
             kind varchar(32) NOT NULL, actor varchar(128) NOT NULL, payload jsonb NOT NULL,
             created_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
    )
    for statement in statements:
        op.execute(statement)
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION industry_v2_reject_mutation()"
        )
    op.execute(
        "ALTER TABLE industry_collection_runs DROP CONSTRAINT industry_collection_runs_status_check"
    )
    op.execute(
        "ALTER TABLE industry_collection_runs ADD CONSTRAINT industry_collection_runs_status_check "
        "CHECK(status IN ('collecting','validating','ready','published','quality_rejected',"
        "'failed','cancelled','exhausted','market_closed'))"
    )


def downgrade() -> None:
    tables = (*TABLES, "industry_collection_runs", "industry_publications")
    guard = " OR ".join(f"EXISTS(SELECT 1 FROM {table} LIMIT 1)" for table in tables)
    op.execute(
        "DO $$ BEGIN IF " + guard + " THEN RAISE EXCEPTION "
        "'PROVIDER_AUDIT_DATA_PRESENT_BLOCKS_DOWNGRADE'; END IF; END $$"
    )
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute(
        "ALTER TABLE industry_collection_runs DROP CONSTRAINT industry_collection_runs_status_check"
    )
    op.execute(
        "ALTER TABLE industry_collection_runs ADD CONSTRAINT industry_collection_runs_status_check "
        "CHECK(status IN ('collecting','validating','ready','published','quality_rejected',"
        "'failed','cancelled','exhausted'))"
    )
