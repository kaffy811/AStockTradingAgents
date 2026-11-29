"""Add versioned industry inputs/publications; preserve all legacy tables."""
from alembic import op

revision = 'i3d4e5f6g7h8'
down_revision = 'h2c3d4e5f6g7'
branch_labels = None
depends_on = None

TABLES = ('industry_collection_runs', 'industry_membership_versions', 'industry_quote_batches',
          'industry_quote_rows', 'industry_publications', 'industry_publication_heads',
          'industry_publication_events')
IMMUTABLE = ('industry_membership_versions', 'industry_quote_batches', 'industry_quote_rows',
             'industry_publications', 'industry_publication_events')

DDL = (
    """CREATE TABLE industry_collection_runs (
      id uuid PRIMARY KEY, request_id uuid NOT NULL UNIQUE,
      dataset_key varchar(64) NOT NULL, trade_date date NOT NULL,
      policy_version varchar(64) NOT NULL, spec_hash varchar(64) NOT NULL,
      attempt_no integer NOT NULL CHECK(attempt_no BETWEEN 1 AND 3),
      fencing_token bigint GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL,
      status varchar(24) NOT NULL CHECK(status IN ('collecting','validating','ready','published','quality_rejected','failed','cancelled','exhausted')),
      phase varchar(24) NOT NULL, started_at timestamptz NOT NULL,
      lease_expires_at timestamptz NOT NULL, finished_at timestamptz,
      reason_code varchar(64), quality jsonb NOT NULL, requests jsonb NOT NULL,
      UNIQUE(dataset_key,trade_date,policy_version,attempt_no),
      CHECK(lease_expires_at > started_at)
    )""",
    """CREATE INDEX ix_industry_run_job ON industry_collection_runs(dataset_key,trade_date,fencing_token DESC)""",
    """CREATE TABLE industry_membership_versions (
      id uuid PRIMARY KEY, trade_date date NOT NULL, content_hash varchar(64) NOT NULL UNIQUE,
      observed_at timestamptz NOT NULL, payload jsonb NOT NULL
    )""",
    """CREATE TABLE industry_quote_batches (
      id uuid PRIMARY KEY, trade_date date NOT NULL, content_hash varchar(64) NOT NULL UNIQUE,
      fetched_at timestamptz NOT NULL, metadata_payload jsonb NOT NULL
    )""",
    """CREATE TABLE industry_quote_rows (
      batch_id uuid NOT NULL REFERENCES industry_quote_batches(id), ts_code varchar(9) NOT NULL,
      "values" jsonb NOT NULL, row_hash varchar(64) NOT NULL, PRIMARY KEY(batch_id,ts_code)
    )""",
    """CREATE TABLE industry_publications (
      id uuid PRIMARY KEY, dataset_key varchar(64) NOT NULL, trade_date date NOT NULL,
      revision integer NOT NULL CHECK(revision > 0),
      run_id uuid NOT NULL UNIQUE REFERENCES industry_collection_runs(id),
      membership_id uuid NOT NULL REFERENCES industry_membership_versions(id),
      quote_batch_id uuid NOT NULL REFERENCES industry_quote_batches(id),
      input_hash varchar(64) NOT NULL, output_hash varchar(64) NOT NULL,
      payload jsonb NOT NULL, policy_version varchar(64) NOT NULL, calculation_version varchar(64) NOT NULL,
      observed_at timestamptz NOT NULL, validated_at timestamptz NOT NULL, sealed_at timestamptz NOT NULL,
      UNIQUE(dataset_key,trade_date,revision), UNIQUE(id,dataset_key,trade_date),
      CHECK(sealed_at >= validated_at AND validated_at >= observed_at)
    )""",
    """CREATE TABLE industry_publication_heads (
      environment varchar(24) NOT NULL CHECK(environment IN ('production','shadow')),
      dataset_key varchar(64) NOT NULL, trade_date date NOT NULL, publication_id uuid,
      generation bigint NOT NULL CHECK(generation > 0), PRIMARY KEY(environment,dataset_key,trade_date),
      FOREIGN KEY(publication_id,dataset_key,trade_date) REFERENCES industry_publications(id,dataset_key,trade_date)
    )""",
    """CREATE TABLE industry_publication_events (
      id uuid PRIMARY KEY, environment varchar(24) NOT NULL CHECK(environment IN ('production','shadow')),
      dataset_key varchar(64) NOT NULL, trade_date date NOT NULL, generation bigint NOT NULL CHECK(generation > 0),
      from_publication_id uuid, to_publication_id uuid,
      event_type varchar(16) NOT NULL CHECK(event_type IN ('promote','rollback','revoke')),
      reason varchar(256) NOT NULL, actor varchar(128) NOT NULL, occurred_at timestamptz NOT NULL,
      UNIQUE(environment,dataset_key,trade_date,generation),
      FOREIGN KEY(from_publication_id,dataset_key,trade_date) REFERENCES industry_publications(id,dataset_key,trade_date),
      FOREIGN KEY(to_publication_id,dataset_key,trade_date) REFERENCES industry_publications(id,dataset_key,trade_date),
      CHECK((event_type='revoke') = (to_publication_id IS NULL))
    )""",
    """CREATE INDEX ix_industry_event_available ON industry_publication_events(environment,dataset_key,trade_date DESC,generation DESC)""",
    """CREATE FUNCTION industry_v2_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'INDUSTRY_V2_IMMUTABLE'; END $$""",
    """CREATE FUNCTION industry_v2_head_requires_event() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE previous_publication uuid;
    BEGIN
      IF TG_OP='DELETE' THEN RAISE EXCEPTION 'INDUSTRY_V2_HEAD_DELETE_FORBIDDEN'; END IF;
      IF TG_OP='UPDATE' THEN
        IF (NEW.environment,NEW.dataset_key,NEW.trade_date) IS DISTINCT FROM
           (OLD.environment,OLD.dataset_key,OLD.trade_date)
        THEN RAISE EXCEPTION 'INDUSTRY_V2_HEAD_KEY_IMMUTABLE'; END IF;
        previous_publication := OLD.publication_id;
      END IF;
      IF TG_OP='INSERT' AND NEW.generation<>1 OR TG_OP='UPDATE' AND NEW.generation<>OLD.generation+1
      THEN RAISE EXCEPTION 'INDUSTRY_V2_HEAD_GENERATION_INVALID'; END IF;
      IF NOT EXISTS (SELECT 1 FROM industry_publication_events e
        WHERE e.environment=NEW.environment AND e.dataset_key=NEW.dataset_key
          AND e.trade_date=NEW.trade_date AND e.generation=NEW.generation
          AND e.from_publication_id IS NOT DISTINCT FROM previous_publication
          AND e.to_publication_id IS NOT DISTINCT FROM NEW.publication_id)
      THEN RAISE EXCEPTION 'INDUSTRY_V2_HEAD_REQUIRES_EVENT'; END IF;
      RETURN NEW;
    END $$""",
    """CREATE FUNCTION industry_v2_event_requires_head() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM industry_publication_heads h WHERE h.environment=NEW.environment
        AND h.dataset_key=NEW.dataset_key AND h.trade_date=NEW.trade_date AND h.generation>=NEW.generation)
      THEN RAISE EXCEPTION 'INDUSTRY_V2_EVENT_REQUIRES_COMMITTED_HEAD'; END IF;
      RETURN NULL;
    END $$""",
)


def upgrade() -> None:
    for statement in DDL:
        op.execute(statement)
    for table in IMMUTABLE:
        op.execute(f'CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} '
                   'FOR EACH ROW EXECUTE FUNCTION industry_v2_reject_mutation()')
    op.execute('CREATE TRIGGER industry_head_audited BEFORE INSERT OR UPDATE OR DELETE '
               'ON industry_publication_heads FOR EACH ROW EXECUTE FUNCTION industry_v2_head_requires_event()')
    op.execute('CREATE CONSTRAINT TRIGGER industry_event_committed AFTER INSERT ON industry_publication_events '
               'DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION industry_v2_event_requires_head()')


def downgrade() -> None:
    # No destructive downgrade after any v2 audit/input/publication was recorded.
    condition = ' OR '.join(f'EXISTS(SELECT 1 FROM {table} LIMIT 1)' for table in TABLES)
    op.execute("DO $$ BEGIN IF " + condition + " THEN RAISE EXCEPTION "
               "'INDUSTRY_V2_DATA_PRESENT_BLOCKS_DOWNGRADE'; END IF; END $$")
    for table in reversed(TABLES):
        op.execute(f'DROP TABLE {table}')
    op.execute('DROP FUNCTION industry_v2_head_requires_event()')
    op.execute('DROP FUNCTION industry_v2_event_requires_head()')
    op.execute('DROP FUNCTION industry_v2_reject_mutation()')
