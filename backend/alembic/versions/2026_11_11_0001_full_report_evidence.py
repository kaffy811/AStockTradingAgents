"""Immutable full-report input revisions and complete page inventories."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "z4a5b6c7d8e9"
down_revision = "y3z4a5b6c7d8"
branch_labels = None
depends_on = None

TABLES = ("report_revisions", "report_evidence_builds", "report_page_artifacts", "report_sections")


def upgrade() -> None:
    op.create_table(
        "report_revisions",
        sa.Column("revision_id", sa.String(64), primary_key=True),
        sa.Column("report_id", sa.Integer, sa.ForeignKey("report_documents.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("ts_code", sa.String(9), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.Column("stored_object_key", sa.String(200), nullable=False),
        sa.Column("metadata_snapshot", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_report_revisions_report_id", "report_revisions", ["report_id"])
    op.create_index("ix_report_revisions_ts_code", "report_revisions", ["ts_code"])
    op.create_table(
        "report_evidence_builds",
        sa.Column("build_id", sa.String(64), primary_key=True),
        sa.Column("revision_id", sa.String(64), sa.ForeignKey("report_revisions.revision_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("parser_version", sa.String(100), nullable=False),
        sa.Column("template", sa.String(32), nullable=False),
        sa.Column("template_version", sa.String(100), nullable=False),
        sa.Column("physical_pages", sa.Integer, nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("manifest", JSONB, nullable=False),
    )
    op.create_table(
        "report_page_artifacts",
        sa.Column("page_id", sa.String(64), primary_key=True),
        sa.Column("build_id", sa.String(64), sa.ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("physical_page", sa.Integer, nullable=False),
        sa.Column("section_id", sa.String(64), nullable=False),
        sa.Column("quality_status", sa.String(32), nullable=False),
        sa.Column("storage_key", sa.String(200), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint("build_id", "physical_page"),
    )
    op.create_table(
        "report_sections",
        sa.Column("section_id", sa.String(64), primary_key=True),
        sa.Column("build_id", sa.String(64), sa.ForeignKey("report_evidence_builds.build_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("parent_section_id", sa.String(64), sa.ForeignKey("report_sections.section_id", ondelete="RESTRICT")),
        sa.Column("page_start", sa.Integer, nullable=False),
        sa.Column("page_end", sa.Integer, nullable=False),
        sa.Column("classification_status", sa.String(32), nullable=False),
    )
    op.execute("""
        CREATE FUNCTION reject_full_report_evidence_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'FULL_REPORT_EVIDENCE_IMMUTABLE' USING ERRCODE = '23000'; END $$
    """)
    for table in TABLES:
        op.execute(f"CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION reject_full_report_evidence_change()")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION reject_full_report_evidence_change()")
