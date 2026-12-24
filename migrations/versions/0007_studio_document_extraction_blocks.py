"""Persist deterministic, source-ordered Studio document extraction blocks."""
from alembic import op
import sqlalchemy as sa


revision = "0007_studio_document_extraction_blocks"
down_revision = "0006_studio_version_snapshots"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()

    if bind.dialect.name == "mysql":
        op.alter_column(
            "alembic_version",
            "version_num",
            existing_type=sa.String(length=32),
            type_=sa.String(length=128),
            existing_nullable=False,
        )

    op.create_table(
        "studio_document_extraction_blocks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("extraction_id", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.String(24), nullable=False),
        sa.Column("block_order", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("structured_content", sa.Text(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("section_reference", sa.String(500), nullable=True),
        sa.Column("source_start", sa.Integer(), nullable=True),
        sa.Column("source_end", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["extraction_id"], ["studio_document_extractions.id"],
            name="fk_studio_extraction_block_run", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("extraction_id", "block_order", name="uq_studio_extraction_block_order"),
        sa.CheckConstraint("block_order >= 0", name="ck_studio_extraction_block_order"),
        sa.CheckConstraint("page_number IS NULL OR page_number > 0", name="ck_studio_extraction_block_page"),
        sa.CheckConstraint("source_start IS NULL OR source_start >= 0", name="ck_studio_extraction_block_source_start"),
        sa.CheckConstraint(
            "source_start IS NULL OR source_end IS NULL OR source_end >= source_start",
            name="ck_studio_extraction_block_source_range",
        ),
        sa.CheckConstraint(
            "block_type IN ('heading', 'paragraph', 'ordered_list', 'unordered_list', 'table', 'code', 'link', 'blockquote', 'page')",
            name="ck_studio_extraction_block_type",
        ),
    )
    op.create_index(
        "ix_studio_extraction_blocks_run_order",
        "studio_document_extraction_blocks",
        ["extraction_id", "block_order"],
    )


def downgrade():
    bind = op.get_bind()
    populated = bind.execute(sa.text("SELECT 1 FROM studio_document_extraction_blocks LIMIT 1")).first()
    if populated:
        raise RuntimeError(
            "Refusing to remove populated Studio extraction blocks. "
            "Use a reviewed forward migration or restore a verified backup."
        )
    op.drop_index("ix_studio_extraction_blocks_run_order", table_name="studio_document_extraction_blocks")
    op.drop_table("studio_document_extraction_blocks")
