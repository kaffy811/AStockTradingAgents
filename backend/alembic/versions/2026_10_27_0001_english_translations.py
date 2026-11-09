"""Persist versioned English display translations."""
from alembic import op
import sqlalchemy as sa

revision = "t8u9v0w1x2y3"
down_revision = "s7t8u9v0w1x2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "english_translations",
        sa.Column("cache_key", sa.String(64), primary_key=True),
        sa.Column("target_language", sa.String(16), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("translated_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        if_not_exists=True,
    )


def downgrade():
    op.drop_table("english_translations")
