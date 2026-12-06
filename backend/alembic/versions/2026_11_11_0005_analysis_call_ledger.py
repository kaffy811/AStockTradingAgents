"""Keep settled upstream outcomes immutable, including cache provenance."""
from alembic import op

revision = "d8e9f0a1b2c3"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION protect_full_analysis_model_call() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'FULL_ANALYSIS_MODEL_CALL_IMMUTABLE'; END IF;
          IF ROW(NEW.run_id,NEW.call_key,NEW.request_sha256,NEW.created_at)
             IS DISTINCT FROM ROW(OLD.run_id,OLD.call_key,OLD.request_sha256,OLD.created_at)
             OR OLD.status NOT IN ('reserved','retryable_rejection')
             OR (OLD.status = 'retryable_rejection' AND NEW.status <> 'reserved')
             OR (OLD.status = 'reserved' AND NEW.status NOT IN ('succeeded','uncertain','retryable_rejection'))
          THEN RAISE EXCEPTION 'FULL_ANALYSIS_MODEL_CALL_IMMUTABLE'; END IF;
          RETURN NEW;
        END $$""")
    op.execute("CREATE TRIGGER immutable_full_analysis_call BEFORE UPDATE OR DELETE ON full_analysis_model_calls "
               "FOR EACH ROW EXECUTE FUNCTION protect_full_analysis_model_call()")
    op.execute("CREATE TRIGGER immutable_full_analysis_call_truncate BEFORE TRUNCATE ON full_analysis_model_calls "
               "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM full_analysis_model_calls) THEN
        RAISE EXCEPTION 'MODEL_CALL_AUDIT_PRESENT_USE_FORWARD_MIGRATION'; END IF; END $$""")
    op.execute("DROP TRIGGER immutable_full_analysis_call_truncate ON full_analysis_model_calls")
    op.execute("DROP TRIGGER immutable_full_analysis_call ON full_analysis_model_calls")
    op.execute("DROP FUNCTION protect_full_analysis_model_call()")
