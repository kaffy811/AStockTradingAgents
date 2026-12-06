"""Explicit template activation, without upgrading old evidence builds."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "c7d8e9f0a1b2"
down_revision = "b6c7d8e9f0a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "full_report_template_releases",
        sa.Column("release_id", sa.String(64), primary_key=True),
        sa.Column("source_build_id", sa.String(64), sa.ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("approved_review_id", UUID(as_uuid=True), sa.ForeignKey("evidence_review_records.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("actor_id", UUID(as_uuid=True), sa.ForeignKey("app_users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False), sa.Column("version", sa.String(100), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False), sa.Column("payload", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("actor_id", "request_key"), sa.UniqueConstraint("approved_review_id"),
    )
    op.execute("CREATE TRIGGER immutable_full_analysis BEFORE UPDATE OR DELETE ON full_report_template_releases "
               "FOR EACH ROW EXECUTE FUNCTION reject_full_analysis_artifact_change()")
    op.execute("CREATE TRIGGER immutable_full_analysis_truncate BEFORE TRUNCATE ON full_report_template_releases "
               "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM full_report_template_releases) THEN
        RAISE EXCEPTION 'TEMPLATE_RELEASE_DATA_PRESENT_USE_FORWARD_MIGRATION'; END IF; END $$""")
    op.drop_table("full_report_template_releases")
