"""Add isolated Project Studio workspace foundation tables.

This revision is additive. It does not alter or copy records in the legacy
Mission 02 tables, including the existing rubric_criteria table.
"""
from alembic import op
import sqlalchemy as sa


revision = "0003_studio_foundation"
down_revision = "0002_hardening"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_projects",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("problem_statement", sa.Text(), nullable=False),
        sa.Column("objectives", sa.Text(), nullable=False),
        sa.Column("proposed_solution", sa.Text(), nullable=False),
        sa.Column("technical_approach", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_projects_owner"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_studio_project_status"),
    )
    op.create_index("ix_studio_projects_owner_status_updated", "studio_projects", ["owner_id", "status", "updated_at"])

    op.create_table(
        "studio_project_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("permission", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("invited_by_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["studio_projects.id"], ondelete="RESTRICT", name="fk_studio_members_project"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_members_user"),
        sa.ForeignKeyConstraint(["invited_by_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_members_inviter"),
        sa.UniqueConstraint("project_id", "user_id", name="uq_studio_project_member"),
        sa.CheckConstraint("permission IN ('viewer', 'editor')", name="ck_studio_member_permission"),
        sa.CheckConstraint("status IN ('active', 'revoked')", name="ck_studio_member_status"),
    )
    op.create_index("ix_studio_project_members_user_status", "studio_project_members", ["user_id", "status"])

    op.create_table(
        "studio_project_invitations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("invited_email", sa.String(191), nullable=False),
        sa.Column("permission", sa.String(20), nullable=False),
        sa.Column("invited_by_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_user_id", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["studio_projects.id"], ondelete="RESTRICT", name="fk_studio_invitations_project"),
        sa.ForeignKeyConstraint(["invited_by_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_invitations_inviter"),
        sa.ForeignKeyConstraint(["accepted_user_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_invitations_accepted_user"),
        sa.UniqueConstraint("token_hash", name="uq_studio_invitation_token_hash"),
        sa.CheckConstraint("permission IN ('viewer', 'editor')", name="ck_studio_invitation_permission"),
        sa.CheckConstraint(
            "(accepted_at IS NULL AND accepted_user_id IS NULL) OR "
            "(accepted_at IS NOT NULL AND accepted_user_id IS NOT NULL)",
            name="ck_studio_invitation_acceptance_pair",
        ),
        sa.CheckConstraint("accepted_at IS NULL OR revoked_at IS NULL", name="ck_studio_invitation_not_accepted_and_revoked"),
    )
    op.create_index("ix_studio_invitations_email_expiry", "studio_project_invitations", ["invited_email", "expires_at"])
    op.create_index("ix_studio_invitations_project_email", "studio_project_invitations", ["project_id", "invited_email", "created_at"])

    op.create_table(
        "studio_project_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("problem_statement", sa.Text(), nullable=False),
        sa.Column("objectives", sa.Text(), nullable=False),
        sa.Column("proposed_solution", sa.Text(), nullable=False),
        sa.Column("technical_approach", sa.Text(), nullable=True),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["studio_projects.id"], ondelete="RESTRICT", name="fk_studio_versions_project"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_versions_creator"),
        sa.UniqueConstraint("project_id", "version_number", name="uq_studio_project_version_number"),
        sa.UniqueConstraint("project_id", "id", name="uq_studio_project_version_project_id"),
        sa.CheckConstraint("version_number > 0", name="ck_studio_project_version_positive"),
    )
    op.create_index("ix_studio_project_versions_project_created", "studio_project_versions", ["project_id", "created_at", "id"])

    op.create_table(
        "studio_project_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(160), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("scan_status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            ondelete="RESTRICT",
            name="fk_studio_document_project_version",
        ),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_documents_uploader"),
        sa.UniqueConstraint("storage_key", name="uq_studio_document_storage_key"),
        sa.CheckConstraint("size_bytes > 0", name="ck_studio_document_positive_size"),
        sa.CheckConstraint(
            "scan_status IN ('pending', 'clean', 'infected', 'failed', 'unscanned')",
            name="ck_studio_document_scan_status",
        ),
    )
    op.create_index("ix_studio_documents_version_scan", "studio_project_documents", ["version_id", "scan_status"])
    op.create_index("ix_studio_documents_project_version", "studio_project_documents", ["project_id", "version_id"])

    op.create_table(
        "studio_document_extractions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("extractor_name", sa.String(80), nullable=False),
        sa.Column("extractor_version", sa.String(80), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["studio_project_documents.id"], ondelete="RESTRICT", name="fk_studio_extractions_document"),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'partial', 'failed', 'unsupported')",
            name="ck_studio_extraction_status",
        ),
        sa.CheckConstraint("page_count IS NULL OR page_count >= 0", name="ck_studio_extraction_page_count"),
    )
    op.create_index("ix_studio_extractions_document_status", "studio_document_extractions", ["document_id", "status"])

    op.create_table(
        "studio_project_milestones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["studio_projects.id"], ondelete="RESTRICT", name="fk_studio_milestones_project"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_milestones_creator"),
        sa.CheckConstraint("status IN ('not_started', 'in_progress', 'completed')", name="ck_studio_milestone_status"),
    )
    op.create_index("ix_studio_milestones_project_status_due", "studio_project_milestones", ["project_id", "status", "due_at"])

    op.create_table(
        "studio_rubric_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT", name="fk_studio_rubric_versions_creator"),
        sa.UniqueConstraint("name", "version_number", name="uq_studio_rubric_name_version"),
        sa.CheckConstraint("version_number > 0", name="ck_studio_rubric_version_positive"),
        sa.CheckConstraint("status IN ('draft', 'active', 'retired')", name="ck_studio_rubric_status"),
    )
    op.create_index("ix_studio_rubric_versions_status_effective", "studio_rubric_versions", ["status", "effective_at"])

    op.create_table(
        "studio_rubric_criteria",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("rubric_version_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("rating_min", sa.Numeric(7, 2), nullable=False),
        sa.Column("rating_max", sa.Numeric(7, 2), nullable=False),
        sa.Column("weight", sa.Numeric(7, 4), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("is_required", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["rubric_version_id"], ["studio_rubric_versions.id"], ondelete="RESTRICT", name="fk_studio_rubric_criteria_version"),
        sa.UniqueConstraint("rubric_version_id", "key", name="uq_studio_rubric_criterion_key"),
        sa.CheckConstraint("rating_min < rating_max", name="ck_studio_rubric_rating_range"),
        sa.CheckConstraint("weight >= 0 AND weight <= 1", name="ck_studio_rubric_weight_range"),
    )
    op.create_index("ix_studio_rubric_criteria_order", "studio_rubric_criteria", ["rubric_version_id", "display_order"])


def downgrade():
    # Only the newly introduced, empty-or-Studio-owned tables are removed.
    # Legacy Mission 02 tables are intentionally not touched by this revision.
    op.drop_index("ix_studio_rubric_criteria_order", table_name="studio_rubric_criteria")
    op.drop_table("studio_rubric_criteria")
    op.drop_index("ix_studio_rubric_versions_status_effective", table_name="studio_rubric_versions")
    op.drop_table("studio_rubric_versions")
    op.drop_index("ix_studio_milestones_project_status_due", table_name="studio_project_milestones")
    op.drop_table("studio_project_milestones")
    op.drop_index("ix_studio_extractions_document_status", table_name="studio_document_extractions")
    op.drop_table("studio_document_extractions")
    op.drop_index("ix_studio_documents_project_version", table_name="studio_project_documents")
    op.drop_index("ix_studio_documents_version_scan", table_name="studio_project_documents")
    op.drop_table("studio_project_documents")
    op.drop_index("ix_studio_project_versions_project_created", table_name="studio_project_versions")
    op.drop_table("studio_project_versions")
    op.drop_index("ix_studio_invitations_project_email", table_name="studio_project_invitations")
    op.drop_index("ix_studio_invitations_email_expiry", table_name="studio_project_invitations")
    op.drop_table("studio_project_invitations")
    op.drop_index("ix_studio_project_members_user_status", table_name="studio_project_members")
    op.drop_table("studio_project_members")
    op.drop_index("ix_studio_projects_owner_status_updated", table_name="studio_projects")
    op.drop_table("studio_projects")
