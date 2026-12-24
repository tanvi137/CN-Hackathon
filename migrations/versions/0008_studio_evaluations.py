"""Add version-bound Project Studio AI evaluation history."""
from alembic import op
import sqlalchemy as sa


revision = "0008_studio_evaluations"
down_revision = "0007_studio_document_extraction_blocks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_evaluations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("project_version_id", sa.Integer(), nullable=False),
        sa.Column("rubric_version_id", sa.Integer(), nullable=False),
        sa.Column("evaluator_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("provider_name", sa.String(80), nullable=True),
        sa.Column("model_name", sa.String(120), nullable=True),
        sa.Column("overall_feedback", sa.Text(), nullable=True),
        sa.Column("weighted_score", sa.Numeric(7, 2), nullable=True),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id", "project_version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_evaluation_project_version", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["rubric_version_id"], ["studio_rubric_versions.id"], name="fk_studio_evaluation_rubric", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluator_id"], ["users.id"], name="fk_studio_evaluation_evaluator", ondelete="RESTRICT"),
        sa.CheckConstraint("status IN ('processing', 'succeeded', 'partial', 'failed')", name="ck_studio_evaluation_status"),
        sa.CheckConstraint("weighted_score IS NULL OR (weighted_score >= 1 AND weighted_score <= 4)", name="ck_studio_evaluation_weighted_score"),
    )
    op.create_index("ix_studio_evaluations_project_version_created", "studio_evaluations", ["project_id", "project_version_id", "created_at"])
    op.create_index("ix_studio_evaluations_status_created", "studio_evaluations", ["status", "created_at"])

    op.create_table(
        "studio_criterion_evaluations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("evaluation_id", sa.Integer(), nullable=False),
        sa.Column("rubric_criterion_id", sa.Integer(), nullable=False),
        sa.Column("rating_status", sa.String(20), nullable=False),
        sa.Column("score", sa.Numeric(7, 2), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("strengths", sa.Text(), nullable=False),
        sa.Column("weaknesses", sa.Text(), nullable=False),
        sa.Column("recommendations", sa.Text(), nullable=False),
        sa.Column("missing_evidence", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["evaluation_id"], ["studio_evaluations.id"], name="fk_studio_criterion_evaluation_run", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["rubric_criterion_id"], ["studio_rubric_criteria.id"], name="fk_studio_criterion_evaluation_rubric", ondelete="RESTRICT"),
        sa.UniqueConstraint("evaluation_id", "rubric_criterion_id", name="uq_studio_evaluation_criterion"),
        sa.CheckConstraint("rating_status IN ('scored', 'not_assessable')", name="ck_studio_criterion_rating_status"),
        sa.CheckConstraint(
            "(rating_status = 'scored' AND score IS NOT NULL AND score >= 1 AND score <= 4) OR "
            "(rating_status = 'not_assessable' AND score IS NULL)",
            name="ck_studio_criterion_score_status",
        ),
    )
    op.create_index("ix_studio_criterion_evaluations_evaluation", "studio_criterion_evaluations", ["evaluation_id"])

    op.create_table(
        "studio_evaluation_evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("evaluation_id", sa.Integer(), nullable=False),
        sa.Column("criterion_evaluation_id", sa.Integer(), nullable=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("project_version_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("extraction_id", sa.Integer(), nullable=False),
        sa.Column("block_id", sa.Integer(), nullable=False),
        sa.Column("relationship_type", sa.String(20), nullable=False),
        sa.ForeignKeyConstraint(["evaluation_id"], ["studio_evaluations.id"], name="fk_studio_evidence_evaluation", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["criterion_evaluation_id"], ["studio_criterion_evaluations.id"], name="fk_studio_evidence_criterion", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["project_id", "project_version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_evidence_project_version", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["document_id"], ["studio_project_documents.id"], name="fk_studio_evidence_document", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["extraction_id"], ["studio_document_extractions.id"], name="fk_studio_evidence_extraction", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["block_id"], ["studio_document_extraction_blocks.id"], name="fk_studio_evidence_block", ondelete="RESTRICT"),
        sa.UniqueConstraint("evaluation_id", "criterion_evaluation_id", "block_id", name="uq_studio_evaluation_evidence_block"),
        sa.CheckConstraint("relationship_type IN ('supports', 'contradicts', 'context')", name="ck_studio_evidence_relationship"),
    )
    op.create_index("ix_studio_evidence_evaluation", "studio_evaluation_evidence", ["evaluation_id"])
    op.create_index("ix_studio_evidence_source", "studio_evaluation_evidence", ["document_id", "extraction_id", "block_id"])


def downgrade():
    bind = op.get_bind()
    for table_name in ("studio_evaluation_evidence", "studio_criterion_evaluations", "studio_evaluations"):
        if bind.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first():
            raise RuntimeError(
                "Refusing to remove populated Studio evaluation history. "
                "Use a reviewed forward migration or restore a verified backup."
            )
    op.drop_index("ix_studio_evidence_source", table_name="studio_evaluation_evidence")
    op.drop_index("ix_studio_evidence_evaluation", table_name="studio_evaluation_evidence")
    op.drop_table("studio_evaluation_evidence")
    op.drop_index("ix_studio_criterion_evaluations_evaluation", table_name="studio_criterion_evaluations")
    op.drop_table("studio_criterion_evaluations")
    op.drop_index("ix_studio_evaluations_status_created", table_name="studio_evaluations")
    op.drop_index("ix_studio_evaluations_project_version_created", table_name="studio_evaluations")
    op.drop_table("studio_evaluations")
