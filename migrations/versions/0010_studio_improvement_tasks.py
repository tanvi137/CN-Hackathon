"""Add Project Studio improvement tasks and append-only task history."""
from alembic import op
import sqlalchemy as sa


revision = "0010_studio_improvement_tasks"
down_revision = "0009_studio_recommendations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_improvement_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("recommendation_id", sa.Integer(), nullable=True),
        sa.Column("evaluation_id", sa.Integer(), nullable=True),
        sa.Column("criterion_evaluation_id", sa.Integer(), nullable=True),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["studio_projects.id"], name="fk_studio_task_project", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recommendation_id"], ["studio_recommendations.id"], name="fk_studio_task_recommendation", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluation_id"], ["studio_evaluations.id"], name="fk_studio_task_evaluation", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["criterion_evaluation_id"], ["studio_criterion_evaluations.id"], name="fk_studio_task_criterion", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], name="fk_studio_task_creator", ondelete="RESTRICT"),
        sa.CheckConstraint("priority IN ('low', 'medium', 'high')", name="ck_studio_task_priority"),
        sa.CheckConstraint("status IN ('pending', 'in_progress', 'completed')", name="ck_studio_task_status"),
        sa.CheckConstraint(
            "(status = 'completed' AND completed_at IS NOT NULL) OR "
            "(status <> 'completed' AND completed_at IS NULL)",
            name="ck_studio_task_completion_timestamp",
        ),
    )
    op.create_index("ix_studio_tasks_project_status_created", "studio_improvement_tasks", ["project_id", "status", "created_at"])
    op.create_index("ix_studio_tasks_recommendation", "studio_improvement_tasks", ["recommendation_id"])

    op.create_table(
        "studio_improvement_task_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["studio_improvement_tasks.id"], name="fk_studio_task_event_task", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], name="fk_studio_task_event_actor", ondelete="RESTRICT"),
        sa.CheckConstraint(
            "event_type IN ('created', 'title_changed', 'description_changed', 'priority_changed', 'status_changed')",
            name="ck_studio_task_event_type",
        ),
    )
    op.create_index("ix_studio_task_events_task_created", "studio_improvement_task_events", ["task_id", "created_at", "id"])


def downgrade():
    connection = op.get_bind()
    for table_name in ("studio_improvement_task_events", "studio_improvement_tasks"):
        if connection.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first():
            raise RuntimeError("Cannot downgrade populated Studio improvement task history.")
    op.drop_index("ix_studio_task_events_task_created", table_name="studio_improvement_task_events")
    op.drop_table("studio_improvement_task_events")
    op.drop_index("ix_studio_tasks_recommendation", table_name="studio_improvement_tasks")
    op.drop_index("ix_studio_tasks_project_status_created", table_name="studio_improvement_tasks")
    op.drop_table("studio_improvement_tasks")
