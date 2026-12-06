"""Append-only reconciliation of confirmed model usage, preserving uncertain reserves."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "e9f0a1b2c3d4"
down_revision = "d8e9f0a1b2c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "full_analysis_quota_settlements",
        sa.Column("call_id", UUID(as_uuid=True), sa.ForeignKey("full_analysis_model_calls.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("reserved_tokens", sa.Integer, nullable=False), sa.Column("charged_tokens", sa.Integer, nullable=False),
        sa.Column("buckets", JSONB, nullable=False), sa.Column("source", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("reserved_tokens > 0 AND charged_tokens >= 0"),
    )
    op.execute("CREATE TRIGGER immutable_full_analysis BEFORE UPDATE OR DELETE ON full_analysis_quota_settlements "
               "FOR EACH ROW EXECUTE FUNCTION reject_full_analysis_artifact_change()")
    op.execute("CREATE TRIGGER immutable_full_analysis_truncate BEFORE TRUNCATE ON full_analysis_quota_settlements "
               "FOR EACH STATEMENT EXECUTE FUNCTION reject_full_analysis_artifact_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM full_analysis_quota_settlements) THEN
        RAISE EXCEPTION 'QUOTA_SETTLEMENT_AUDIT_PRESENT_USE_FORWARD_MIGRATION'; END IF; END $$""")
    op.drop_table("full_analysis_quota_settlements")
