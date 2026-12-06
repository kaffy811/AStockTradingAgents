"""Append-only private user admission; existing internal/public guards stay intact."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "h2c3d4e5f6g7"
down_revision = "g1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "full_analysis_user_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("app_users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("owner_id", "request_key"), sa.UniqueConstraint("run_id"),
        sa.CheckConstraint("kind IN ('generation', 'followup')"),
    )
    op.create_index("ix_full_analysis_user_jobs_owner_id", "full_analysis_user_jobs", ["owner_id"])
    op.execute("CREATE TRIGGER immutable_full_analysis BEFORE UPDATE OR DELETE ON full_analysis_user_jobs "
               "FOR EACH ROW EXECUTE FUNCTION reject_full_analysis_artifact_change()")
    op.execute("CREATE TRIGGER immutable_full_analysis_truncate BEFORE TRUNCATE ON full_analysis_user_jobs "
               "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM full_analysis_user_jobs LIMIT 1) THEN
        RAISE EXCEPTION 'USER_JOB_AUDIT_PRESENT_USE_FORWARD_MIGRATION'; END IF; END $$""")
    op.drop_table("full_analysis_user_jobs")
