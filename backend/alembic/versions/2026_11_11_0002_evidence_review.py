"""Append-only G1 roles and independent evidence reviews."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "a5b6c7d8e9f0"
down_revision = "z4a5b6c7d8e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    user_fk = lambda: sa.ForeignKey("app_users.id", ondelete="RESTRICT")
    op.create_table(
        "evidence_review_role_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("subject_id", UUID(as_uuid=True), user_fk(), nullable=False),
        sa.Column("actor_id", UUID(as_uuid=True), user_fk(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("granted", sa.Boolean, nullable=False),
        sa.Column("sequence", sa.Integer, nullable=False),
        sa.Column("previous_id", UUID(as_uuid=True), sa.ForeignKey("evidence_review_role_events.id", ondelete="RESTRICT")),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(2000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("subject_id", "role", "sequence"),
        sa.UniqueConstraint("actor_id", "request_key"),
        sa.CheckConstraint("role IN ('operator','reviewer')"), sa.CheckConstraint("sequence > 0"),
    )
    op.create_table(
        "evidence_review_records",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("build_id", sa.String(64), sa.ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("revision_id", sa.String(64), sa.ForeignKey("report_revisions.revision_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("pdf_sha256", sa.String(64), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("evidence_sha256", sa.String(64), nullable=False),
        sa.Column("target_kind", sa.String(16), nullable=False),
        sa.Column("target_id", sa.String(100), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("actor_id", UUID(as_uuid=True), user_fk(), nullable=False),
        sa.Column("actor_role", sa.String(16), nullable=False),
        sa.Column("sequence", sa.Integer, nullable=False),
        sa.Column("previous_id", UUID(as_uuid=True), sa.ForeignKey("evidence_review_records.id", ondelete="RESTRICT")),
        sa.Column("reference_id", UUID(as_uuid=True), sa.ForeignKey("evidence_review_records.id", ondelete="RESTRICT")),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("record_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("build_id", "target_kind", "target_id", "sequence"),
        sa.UniqueConstraint("actor_id", "request_key"),
        sa.CheckConstraint("target_kind IN ('field','page','template')"),
        sa.CheckConstraint("action IN ('propose','approve','reject','withdraw')"),
        sa.CheckConstraint("actor_role IN ('operator','reviewer')"), sa.CheckConstraint("sequence > 0"),
        sa.CheckConstraint("(action = 'propose' AND reference_id IS NULL) OR (action <> 'propose' AND reference_id IS NOT NULL)"),
    )
    op.execute("""CREATE FUNCTION reject_evidence_review_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'EVIDENCE_REVIEW_APPEND_ONLY' USING ERRCODE = '23000'; END $$""")
    for table in ("evidence_review_role_events", "evidence_review_records"):
        op.execute(f"CREATE TRIGGER immutable_review BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION reject_evidence_review_change()")
        op.execute(f"CREATE TRIGGER immutable_review_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION reject_evidence_review_change()")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM evidence_review_records)
           OR EXISTS (SELECT 1 FROM evidence_review_role_events) THEN
            RAISE EXCEPTION 'REVIEW_AUDIT_DATA_PRESENT_USE_FORWARD_MIGRATION';
        END IF;
    END $$""")
    op.drop_table("evidence_review_records")
    op.drop_table("evidence_review_role_events")
    op.execute("DROP FUNCTION reject_evidence_review_change()")
