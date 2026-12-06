"""Internal-only persistent full-report generation and transactional quotas."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "b6c7d8e9f0a1"
down_revision = "a5b6c7d8e9f0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "full_analysis_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("owner_id", UUID(as_uuid=True), sa.ForeignKey("app_users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False),
        sa.Column("build_id", sa.String(64), sa.ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False), sa.Column("input_bundle", JSONB, nullable=False),
        sa.Column("provider", sa.String(32), nullable=False), sa.Column("model", sa.String(100), nullable=False),
        sa.Column("audience", sa.String(16), nullable=False), sa.Column("release_eligible", sa.Boolean, nullable=False),
        sa.Column("status", sa.String(32), nullable=False), sa.Column("stage", sa.String(64), nullable=False),
        sa.Column("generation", sa.Integer, nullable=False), sa.Column("worker_id", sa.String(100)),
        sa.Column("lease_until", sa.DateTime(timezone=True)), sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("cancel_requested", sa.Boolean, nullable=False), sa.Column("error_code", sa.String(100)),
        sa.Column("retryable", sa.Boolean, nullable=False), sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("owner_id", "request_key"),
        sa.CheckConstraint("audience = 'internal' AND release_eligible = false"),
        sa.CheckConstraint("status IN ('queued','running','failed','cancelled','draft_ready','partial')"),
    )
    op.create_index("ix_full_analysis_runs_owner_id", "full_analysis_runs", ["owner_id"])
    op.create_index("ix_full_analysis_runs_status", "full_analysis_runs", ["status"])
    op.create_table(
        "full_analysis_artifacts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", UUID(as_uuid=True), sa.ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("artifact_key", sa.String(120), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False), sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("run_id", "artifact_key"),
    )
    op.create_index("ix_full_analysis_artifacts_run_id", "full_analysis_artifacts", ["run_id"])
    op.create_table(
        "full_analysis_events", sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("run_id", UUID(as_uuid=True), sa.ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("generation", sa.Integer, nullable=False), sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("details", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_full_analysis_events_run_id", "full_analysis_events", ["run_id"])
    op.create_table("full_analysis_quotas", sa.Column("bucket", sa.String(120), primary_key=True),
                    sa.Column("tokens", sa.Integer, nullable=False), sa.Column("calls", sa.Integer, nullable=False),
                    sa.CheckConstraint("tokens >= 0 AND calls >= 0"))
    op.create_table(
        "full_analysis_model_calls", sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", UUID(as_uuid=True), sa.ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("call_key", sa.String(120), nullable=False), sa.Column("generation", sa.Integer, nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False), sa.Column("reserved_tokens", sa.Integer, nullable=False),
        sa.Column("used_tokens", sa.Integer), sa.Column("status", sa.String(32), nullable=False),
        sa.Column("response", JSONB), sa.Column("response_sha256", sa.String(64)), sa.Column("provider_metadata", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("run_id", "call_key"), sa.CheckConstraint("reserved_tokens > 0"),
    )
    op.create_index("ix_full_analysis_model_calls_run_id", "full_analysis_model_calls", ["run_id"])
    op.execute("""CREATE FUNCTION reject_full_analysis_artifact_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'FULL_ANALYSIS_ARTIFACT_APPEND_ONLY' USING ERRCODE = '23000'; END $$""")
    for table in ("full_analysis_artifacts", "full_analysis_events"):
        op.execute(f"CREATE TRIGGER immutable_full_analysis BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION reject_full_analysis_artifact_change()")
        op.execute(f"CREATE TRIGGER immutable_full_analysis_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")
    op.execute("""CREATE FUNCTION protect_full_analysis_input() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'FULL_ANALYSIS_INPUT_IMMUTABLE'; END IF;
          IF ROW(NEW.owner_id,NEW.request_key,NEW.build_id,NEW.input_sha256,NEW.input_bundle,NEW.provider,NEW.model,
                 NEW.audience,NEW.release_eligible,NEW.created_at)
             IS DISTINCT FROM ROW(OLD.owner_id,OLD.request_key,OLD.build_id,OLD.input_sha256,OLD.input_bundle,OLD.provider,OLD.model,
                 OLD.audience,OLD.release_eligible,OLD.created_at)
          THEN RAISE EXCEPTION 'FULL_ANALYSIS_INPUT_IMMUTABLE'; END IF;
          RETURN NEW;
        END $$""")
    op.execute("CREATE TRIGGER immutable_full_analysis_input BEFORE UPDATE OR DELETE ON full_analysis_runs "
               "FOR EACH ROW EXECUTE FUNCTION protect_full_analysis_input()")
    op.execute("CREATE TRIGGER immutable_full_analysis_truncate BEFORE TRUNCATE ON full_analysis_runs "
               "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM full_analysis_runs)
        OR EXISTS (SELECT 1 FROM full_analysis_model_calls) OR EXISTS (SELECT 1 FROM full_analysis_quotas)
        THEN RAISE EXCEPTION 'FULL_ANALYSIS_DATA_PRESENT_USE_FORWARD_MIGRATION'; END IF; END $$""")
    for table in ("full_analysis_model_calls", "full_analysis_quotas", "full_analysis_events", "full_analysis_artifacts", "full_analysis_runs"):
        op.drop_table(table)
    op.execute("DROP FUNCTION protect_full_analysis_input()")
    op.execute("DROP FUNCTION reject_full_analysis_artifact_change()")
