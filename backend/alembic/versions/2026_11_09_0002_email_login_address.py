"""Store explicitly verified email sign-in identities."""
from alembic import op
import sqlalchemy as sa

revision = "w1x2y3z4a5b6"
down_revision = "v0w1x2y3z4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_users", sa.Column("email_login_address", sa.String(254), nullable=True))
    op.create_unique_constraint("uq_app_users_email_login_address", "app_users", ["email_login_address"])


def downgrade() -> None:
    op.drop_constraint("uq_app_users_email_login_address", "app_users", type_="unique")
    op.drop_column("app_users", "email_login_address")
