"""Store one observed Tushare daily batch and coverage audit per trade date."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "y3z4a5b6c7d8"
down_revision = "x2y3z4a5b6c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shared_daily_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("trade_date", sa.Date(), nullable=False, unique=True),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("requests", JSONB(), nullable=False),
        sa.Column("coverage", JSONB(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("fetched_at", sa.DateTime(timezone=True)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("input_hash", sa.String(64)),
        sa.Column("failure", sa.String(64)),
    )
    op.create_table(
        "shared_daily_quotes",
        sa.Column("batch_id", sa.Uuid(), sa.ForeignKey("shared_daily_batches.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("ts_code", sa.String(9), primary_key=True),
        sa.Column("values", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("shared_daily_quotes")
    op.drop_table("shared_daily_batches")
