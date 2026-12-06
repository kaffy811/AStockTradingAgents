"""Separate AI-only Beta resources; professional/internal constraints unchanged."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "g1b2c3d4e5f6"
down_revision = "f0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "full_analysis_beta_assessments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("actor_id", UUID(as_uuid=True), sa.ForeignKey("app_users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", UUID(as_uuid=True), sa.ForeignKey("full_analysis_runs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payload", JSONB, nullable=False), sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("actor_id", "request_key"),
    )
    op.create_table(
        "full_analysis_beta_release_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("actor_id", UUID(as_uuid=True), sa.ForeignKey("app_users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False),
        sa.Column("assessment_id", UUID(as_uuid=True), sa.ForeignKey("full_analysis_beta_assessments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer, nullable=False), sa.Column("action", sa.String(16), nullable=False),
        sa.Column("payload", JSONB, nullable=False), sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("actor_id", "request_key"), sa.UniqueConstraint("assessment_id", "sequence"),
        sa.CheckConstraint("sequence > 0 AND action IN ('publish','withdraw')"),
    )
    for table in ("full_analysis_beta_assessments", "full_analysis_beta_release_events"):
        op.execute(f"CREATE TRIGGER immutable_full_analysis_beta BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION reject_full_analysis_artifact_change()")
        op.execute(f"CREATE TRIGGER immutable_full_analysis_beta_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM full_analysis_beta_assessments)
           OR EXISTS (SELECT 1 FROM full_analysis_beta_release_events) THEN
            RAISE EXCEPTION 'BETA_AUDIT_PRESENT_USE_FORWARD_MIGRATION';
        END IF; END $$""")
    op.drop_table("full_analysis_beta_release_events")
    op.drop_table("full_analysis_beta_assessments")
