"""Register shared SSE and JSON chat turns."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "v0w1x2y3z4a5"
down_revision = "u9v0w1x2y3z4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "chat_turns",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("user_id", uuid, sa.ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", uuid, sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_turn_id", uuid, nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(80)),
        sa.Column("user_message_id", uuid, sa.ForeignKey("chat_messages.id", ondelete="SET NULL")),
        sa.Column("assistant_message_id", uuid, sa.ForeignKey("chat_messages.id", ondelete="SET NULL")),
        sa.UniqueConstraint("user_id", "session_id", "client_turn_id", name="uq_chat_turn_owner_session_client"),
        sa.CheckConstraint("status IN ('running', 'completed', 'failed', 'interrupted')", name="ck_chat_turn_status"),
    )
    op.create_index("idx_chat_turn_session", "chat_turns", ["session_id"])


def downgrade() -> None:
    op.drop_table("chat_turns")
