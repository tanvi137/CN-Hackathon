"""Snapshot complete Studio project context and version finalization state."""
from alembic import op
import sqlalchemy as sa


revision = "0006_studio_version_snapshots"
down_revision = "0005_studio_project_context"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("studio_project_versions") as batch_op:
        batch_op.add_column(sa.Column("academic_level", sa.String(32), nullable=True))
        batch_op.add_column(sa.Column("academic_period", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("domain", sa.String(120), nullable=True))
        batch_op.add_column(sa.Column("project_type", sa.String(80), nullable=True))
        batch_op.add_column(sa.Column("constraints", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("evaluation_expectations", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("additional_context", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("is_finalized", sa.Boolean(), nullable=False, server_default=sa.text("1"))
        )
        batch_op.add_column(sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_check_constraint(
            "ck_studio_version_academic_level",
            "academic_level IS NULL OR academic_level IN "
            "('high_school', 'undergraduate_year_1', 'undergraduate_year_2', "
            "'undergraduate_year_3', 'undergraduate_year_4', 'masters', 'phd')",
        )


def downgrade():
    bind = op.get_bind()
    protected = bind.execute(
        sa.text(
            "SELECT 1 FROM studio_project_versions WHERE academic_level IS NOT NULL "
            "OR academic_period IS NOT NULL OR domain IS NOT NULL OR project_type IS NOT NULL "
            "OR constraints IS NOT NULL OR evaluation_expectations IS NOT NULL "
            "OR additional_context IS NOT NULL OR is_finalized = 0 OR finalized_at IS NOT NULL "
            "LIMIT 1"
        )
    ).first()
    if protected:
        raise RuntimeError(
            "Refusing to downgrade populated Studio version snapshots or draft/finalization state. "
            "Use a reviewed forward migration or restore a verified backup."
        )
    with op.batch_alter_table("studio_project_versions") as batch_op:
        batch_op.drop_constraint("ck_studio_version_academic_level", type_="check")
        for column in (
            "finalized_at",
            "is_finalized",
            "additional_context",
            "evaluation_expectations",
            "constraints",
            "project_type",
            "domain",
            "academic_period",
            "academic_level",
        ):
            batch_op.drop_column(column)
