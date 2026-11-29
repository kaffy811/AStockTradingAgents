"""Index general CNINFO disclosures separately from periodic report PDFs."""
from alembic import op
import sqlalchemy as sa

revision = "x2y3z4a5b6c7"
down_revision = "w1x2y3z4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "company_announcements",
        sa.Column("ts_code", sa.String(9), primary_key=True),
        sa.Column("announcement_id", sa.String(20), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("disclosure_date", sa.Date, nullable=False),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_company_announcements_security_date", "company_announcements", ["ts_code", "disclosure_date"])


def downgrade() -> None:
    op.drop_index("ix_company_announcements_security_date", table_name="company_announcements")
    op.drop_table("company_announcements")
