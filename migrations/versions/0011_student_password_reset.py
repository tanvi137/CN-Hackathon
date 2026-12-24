"""Add single-use Student password resets and session revocation versions."""
from alembic import op
import sqlalchemy as sa

revision = "0011_student_password_reset"
down_revision = "0010_studio_improvement_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default=sa.text("0")))
    op.create_table(
        "student_password_reset_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_student_reset_user", ondelete="RESTRICT"),
        sa.UniqueConstraint("token_hash", name="uq_student_password_reset_token_hash"),
        sa.CheckConstraint("used_at IS NULL OR revoked_at IS NULL", name="ck_student_reset_token_state"),
    )
    op.create_index("ix_student_password_reset_user_expiry", "student_password_reset_tokens", ["user_id", "expires_at"])


def downgrade():
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM student_password_reset_tokens LIMIT 1")).first() or connection.execute(
        sa.text("SELECT 1 FROM users WHERE session_version <> 0 LIMIT 1")
    ).first():
        raise RuntimeError("Cannot downgrade populated reset history or session revocations.")
    op.drop_table("student_password_reset_tokens")
    op.drop_column("users", "session_version")
