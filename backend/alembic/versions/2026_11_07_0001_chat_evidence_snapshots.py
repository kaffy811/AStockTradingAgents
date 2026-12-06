"""Persist checked chat evidence alongside its assistant message."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "u9v0w1x2y3z4"
down_revision = "t8u9v0w1x2y3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_evidence_snapshots",
        sa.Column("message_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("chat_messages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("answer_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("""
        CREATE FUNCTION reject_chat_evidence_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'chat evidence snapshots are immutable';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER chat_evidence_immutable BEFORE UPDATE ON chat_evidence_snapshots
        FOR EACH ROW EXECUTE FUNCTION reject_chat_evidence_update()
    """)


def downgrade() -> None:
    op.drop_table("chat_evidence_snapshots")
    op.execute("DROP FUNCTION reject_chat_evidence_update()")
