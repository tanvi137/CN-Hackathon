"""Promote participant accounts to Student and disable historical Judges.

User IDs, password hashes, and all foreign-key relationships are preserved.
Judge rows remain in users so legacy assignments and evaluations remain linked.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "0004_student_admin_identity"
down_revision = "0003_studio_foundation"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    dialect_name = bind.dialect.name

    # MySQL ENUM must accept STUDENT before existing participant values can be
    # updated. SQLite stores this field as VARCHAR and needs only the data update.
    if dialect_name == "mysql":
        op.alter_column(
            "users",
            "role",
            existing_type=mysql.ENUM("PARTICIPANT", "JUDGE", "ADMIN", name="userrole"),
            type_=mysql.ENUM("PARTICIPANT", "STUDENT", "JUDGE", "ADMIN", name="userrole"),
            existing_nullable=False,
        )

    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column("users", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))

    op.execute("UPDATE users SET role = 'STUDENT' WHERE role = 'PARTICIPANT'")
    disabled_timestamp = "UTC_TIMESTAMP()" if dialect_name == "mysql" else "CURRENT_TIMESTAMP"
    op.execute(
        f"UPDATE users SET is_active = 0, disabled_at = {disabled_timestamp} WHERE role = 'JUDGE'"
    )

    # The legacy FK used ON DELETE CASCADE. Preserve the relationship but make
    # user deletion restrictive so historical judge/evaluation rows cannot be
    # erased through a parent-account delete.
    if dialect_name == "mysql":
        inspector = sa.inspect(bind)
        judge_fk = next(
            item for item in inspector.get_foreign_keys("judge_assignments")
            if item.get("constrained_columns") == ["judge_id"]
        )
        op.drop_constraint(judge_fk["name"], "judge_assignments", type_="foreignkey")
        op.create_foreign_key(
            "fk_judge_assignments_judge_user",
            "judge_assignments",
            "users",
            ["judge_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    elif dialect_name == "sqlite":
        with op.batch_alter_table(
            "judge_assignments",
            naming_convention={
                "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"
            },
        ) as batch_op:
            batch_op.drop_constraint(
                "fk_judge_assignments_judge_id_users", type_="foreignkey"
            )
            batch_op.create_foreign_key(
                "fk_judge_assignments_judge_user",
                "users",
                ["judge_id"],
                ["id"],
                ondelete="RESTRICT",
            )


def downgrade():
    # Re-enabling Judge accounts or rewriting student roles is unsafe and would
    # change authentication semantics. Recovery uses a reviewed forward fix or
    # a database restore, never an automatic downgrade.
    raise RuntimeError(
        "This identity migration is intentionally irreversible; restore a verified backup or apply a reviewed forward migration."
    )
