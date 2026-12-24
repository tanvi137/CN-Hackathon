"""Add mentorship context and hashed email-verification tokens.

All project context columns are nullable so existing Studio rows remain intact.
Legacy Mission 02 tables are not changed by this revision.
"""
from alembic import op
import sqlalchemy as sa


revision = "0005_studio_project_context"
down_revision = "0004_student_admin_identity"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("studio_projects") as batch_op:
        batch_op.add_column(sa.Column("academic_level", sa.String(32), nullable=True))
        batch_op.add_column(sa.Column("academic_period", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("domain", sa.String(120), nullable=True))
        batch_op.add_column(sa.Column("project_type", sa.String(80), nullable=True))
        batch_op.add_column(sa.Column("constraints", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("evaluation_expectations", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("additional_context", sa.Text(), nullable=True))
        batch_op.create_check_constraint(
            "ck_studio_project_academic_level",
            "academic_level IS NULL OR academic_level IN "
            "('high_school', 'undergraduate_year_1', 'undergraduate_year_2', "
            "'undergraduate_year_3', 'undergraduate_year_4', 'masters', 'phd')",
        )
    op.create_table(
        "studio_email_verification_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="RESTRICT",
            name="fk_studio_email_verification_user",
        ),
        sa.UniqueConstraint("token_hash", name="uq_studio_email_verification_token_hash"),
        sa.CheckConstraint(
            "used_at IS NULL OR revoked_at IS NULL",
            name="ck_studio_email_token_not_used_and_revoked",
        ),
    )
    op.create_index(
        "ix_studio_email_verification_user_expiry",
        "studio_email_verification_tokens",
        ["user_id", "expires_at"],
    )


def downgrade():
    bind = op.get_bind()
    populated_context = bind.execute(
        sa.text(
            "SELECT 1 FROM studio_projects WHERE academic_level IS NOT NULL "
            "OR academic_period IS NOT NULL OR domain IS NOT NULL OR project_type IS NOT NULL "
            "OR constraints IS NOT NULL OR evaluation_expectations IS NOT NULL "
            "OR additional_context IS NOT NULL LIMIT 1"
        )
    ).first()
    stored_tokens = bind.execute(
        sa.text("SELECT 1 FROM studio_email_verification_tokens LIMIT 1")
    ).first()
    if populated_context or stored_tokens:
        raise RuntimeError(
            "Refusing to downgrade populated Project Studio context or email-verification history. "
            "Use a reviewed forward migration or restore a verified backup."
        )

    op.drop_index(
        "ix_studio_email_verification_user_expiry",
        table_name="studio_email_verification_tokens",
    )
    op.drop_table("studio_email_verification_tokens")
    with op.batch_alter_table("studio_projects") as batch_op:
        batch_op.drop_constraint("ck_studio_project_academic_level", type_="check")
        for column in (
            "additional_context",
            "evaluation_expectations",
            "constraints",
            "project_type",
            "domain",
            "academic_period",
            "academic_level",
        ):
            batch_op.drop_column(column)
