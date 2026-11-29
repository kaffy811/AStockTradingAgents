"""Extend existing append-only review streams for professional adjudications."""
from alembic import op
import sqlalchemy as sa

revision = 'f0a1b2c3d4e5'
down_revision = 'e9f0a1b2c3d4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint('evidence_review_records_target_kind_check','evidence_review_records',type_='check')
    op.create_check_constraint('evidence_review_records_target_kind_check','evidence_review_records',
                              "target_kind IN ('field','page','template','section','alignment','publication')")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM evidence_review_records WHERE target_kind IN ('section','alignment','publication')) THEN
            RAISE EXCEPTION 'REVIEW_ADJUDICATION_AUDIT_DATA_PRESENT' USING ERRCODE='23000';
        END IF; END $$""")
    op.drop_constraint('evidence_review_records_target_kind_check','evidence_review_records',type_='check')
    op.create_check_constraint('evidence_review_records_target_kind_check','evidence_review_records',
                              "target_kind IN ('field','page','template')")
