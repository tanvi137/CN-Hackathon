"""Persist evaluation-bound Project Studio recommendations."""
from alembic import op
import sqlalchemy as sa


revision = "0009_studio_recommendations"
down_revision = "0008_studio_evaluations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_recommendations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("project_version_id", sa.Integer(), nullable=False),
        sa.Column("evaluation_id", sa.Integer(), nullable=False),
        sa.Column("criterion_evaluation_id", sa.Integer(), nullable=False),
        sa.Column("criterion_key", sa.String(80), nullable=False),
        sa.Column("recommendation_order", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("expected_outcome", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(20), nullable=False),
        sa.Column("priority_score", sa.Numeric(7, 4), nullable=False),
        sa.Column("academic_level", sa.String(32), nullable=True),
        sa.Column("context_basis", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "project_version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_recommendation_project_version", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_id"], ["studio_evaluations.id"],
            name="fk_studio_recommendation_evaluation", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["criterion_evaluation_id"], ["studio_criterion_evaluations.id"],
            name="fk_studio_recommendation_criterion", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "evaluation_id", "criterion_evaluation_id", "recommendation_order",
            name="uq_studio_recommendation_order",
        ),
        sa.CheckConstraint("priority IN ('low', 'medium', 'high')", name="ck_studio_recommendation_priority"),
        sa.CheckConstraint("priority_score >= 0 AND priority_score <= 1", name="ck_studio_recommendation_priority_score"),
    )
    op.create_index("ix_studio_recommendations_project_created", "studio_recommendations", ["project_id", "created_at"])
    op.create_index("ix_studio_recommendations_evaluation", "studio_recommendations", ["evaluation_id", "criterion_key"])

    op.create_table(
        "studio_recommendation_evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("recommendation_id", sa.Integer(), nullable=False),
        sa.Column("evaluation_evidence_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["recommendation_id"], ["studio_recommendations.id"],
            name="fk_studio_recommendation_evidence_recommendation", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_evidence_id"], ["studio_evaluation_evidence.id"],
            name="fk_studio_recommendation_evidence_source", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "recommendation_id", "evaluation_evidence_id", name="uq_studio_recommendation_evidence"
        ),
    )
    op.create_index(
        "ix_studio_recommendation_evidence_evidence",
        "studio_recommendation_evidence", ["evaluation_evidence_id"],
    )


def downgrade():
    connection = op.get_bind()
    for table_name in ("studio_recommendation_evidence", "studio_recommendations"):
        if connection.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first():
            raise RuntimeError("Cannot downgrade populated Studio recommendation history.")
    op.drop_index("ix_studio_recommendation_evidence_evidence", table_name="studio_recommendation_evidence")
    op.drop_table("studio_recommendation_evidence")
    op.drop_index("ix_studio_recommendations_evaluation", table_name="studio_recommendations")
    op.drop_index("ix_studio_recommendations_project_created", table_name="studio_recommendations")
    op.drop_table("studio_recommendations")
