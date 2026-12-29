import enum
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    Numeric,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Index,
    text,
    String,
    Text,
    LargeBinary,
    UniqueConstraint,
)
from sqlalchemy.types import TypeDecorator
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from sqlalchemy.orm import relationship
from app.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Persist UTC wall-clock values and always return aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Naive timestamps cannot be written; use an explicit timezone")
        value = value.astimezone(timezone.utc)
        # MySQL DATETIME stores no zone metadata; write UTC-naive by explicit policy.
        return value.replace(tzinfo=None) if dialect.name == "mysql" else value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class UserRole(str, enum.Enum):
    PARTICIPANT = "participant"
    STUDENT = "student"
    JUDGE = "judge"
    ADMIN = "admin"


class SubmissionStatus(str, enum.Enum):
    DRAFT = "draft"
    SEALED = "sealed"


class AssignmentStatus(str, enum.Enum):
    PENDING = "pending"
    REVIEWED = "reviewed"


# 1. Users
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    full_name = Column(String(120), nullable=False)
    email = Column(String(191), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(Enum(UserRole), default=UserRole.STUDENT, nullable=False)
    avatar_url = Column(String(500), nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    disabled_at = Column(UTCDateTime(), nullable=True)
    email_verified_at = Column(UTCDateTime(), nullable=True)
    session_version = Column(Integer, nullable=False, default=0, server_default=text("0"))

    team_memberships = relationship("TeamMember", back_populates="user", cascade="all, delete-orphan")
    # Historical assignments/evaluations must never be removed as a side effect
    # of deleting or detaching a Judge user. The database FK is restrictive too.
    judge_assignments = relationship("JudgeAssignment", back_populates="judge", passive_deletes=True)
    studio_email_verification_tokens = relationship(
        "StudioEmailVerificationToken", back_populates="user", passive_deletes=True
    )


# 2. Teams (Clans)
class Team(Base):
    __tablename__ = "teams"

    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    track = Column(String(80), nullable=False, default="Open Innovation")
    kamon_symbol = Column(String(50), nullable=False, default="mitsudomoe")
    invite_code = Column(String(16), unique=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(UTCDateTime(), default=utcnow)

    members = relationship("TeamMember", back_populates="team", cascade="all, delete-orphan")
    submission = relationship("Submission", back_populates="team", uselist=False, cascade="all, delete-orphan")


class TeamMember(Base):
    __tablename__ = "team_members"
    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_team_user"),
        Index("ix_team_members_user_team", "user_id", "team_id"),
    )

    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_in_team = Column(String(80), default="Builder")
    joined_at = Column(UTCDateTime(), default=utcnow)

    team = relationship("Team", back_populates="members")
    user = relationship("User", back_populates="team_memberships")


# 3. Mission Scrolls (Project Submissions)
class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        Index("ix_submissions_status_updated_id", "status", "updated_at", "id"),
        CheckConstraint(
            "document_scan_status IS NULL OR document_scan_status IN ('pending', 'clean', 'infected', 'failed', 'unscanned')",
            name="ck_submission_scan_status",
        ),
    )

    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), unique=True, nullable=False)
    title = Column(String(180), nullable=False)
    tagline = Column(String(280), nullable=False)
    description = Column(Text, nullable=False)
    tech_stack = Column(String(300), nullable=True)
    repo_url = Column(String(500), nullable=False)
    demo_url = Column(String(500), nullable=True)
    document_url = Column(String(500), nullable=True)
    document_scan_status = Column(String(16), nullable=True, default="unscanned")
    status = Column(Enum(SubmissionStatus), default=SubmissionStatus.DRAFT, nullable=False)
    seal_hash = Column(String(32), nullable=True)
    submitted_at = Column(UTCDateTime(), nullable=True)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    team = relationship("Team", back_populates="submission")
    assignments = relationship("JudgeAssignment", back_populates="submission", cascade="all, delete-orphan")


# 4. Custom Rubric Criteria
class RubricCriterion(Base):
    __tablename__ = "rubric_criteria"
    __table_args__ = (CheckConstraint("weight >= 0 AND weight <= 1", name="ck_rubric_weight_range"),)

    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    max_score = Column(Integer, default=10, nullable=False)
    weight = Column(Numeric(5, 4), default=1.0, nullable=False)
    display_order = Column(Integer, default=0, nullable=False)


# 5. Judge Assignments & Evaluations (Review Chamber)
class JudgeAssignment(Base):
    __tablename__ = "judge_assignments"
    __table_args__ = (
        UniqueConstraint("judge_id", "submission_id", name="uq_judge_submission"),
        Index("ix_judge_assignments_judge_assigned_id", "judge_id", "assigned_at", "id"),
    )

    id = Column(Integer, primary_key=True)
    judge_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    submission_id = Column(Integer, ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False)
    status = Column(Enum(AssignmentStatus), default=AssignmentStatus.PENDING, nullable=False)
    assigned_at = Column(UTCDateTime(), default=utcnow)

    judge = relationship("User", back_populates="judge_assignments")
    submission = relationship("Submission", back_populates="assignments")
    evaluation = relationship("Evaluation", back_populates="assignment", uselist=False, cascade="all, delete-orphan")


class Evaluation(Base):
    __tablename__ = "evaluations"
    __table_args__ = (
        CheckConstraint("total_weighted_score >= 0 AND total_weighted_score <= 10", name="ck_evaluation_score_range"),
        Index("ix_evaluations_evaluated_id", "evaluated_at", "id"),
    )

    id = Column(Integer, primary_key=True)
    assignment_id = Column(Integer, ForeignKey("judge_assignments.id", ondelete="CASCADE"), unique=True, nullable=False)
    overall_feedback = Column(Text, nullable=True)
    private_notes = Column(Text, nullable=True)
    total_weighted_score = Column(Numeric(4, 2), default=0.0, nullable=False)
    is_finalized = Column(Boolean, default=True, nullable=False)
    evaluated_at = Column(UTCDateTime(), default=utcnow)

    assignment = relationship("JudgeAssignment", back_populates="evaluation")
    scores = relationship("CriterionScore", back_populates="evaluation", cascade="all, delete-orphan")


class CriterionScore(Base):
    __tablename__ = "criterion_scores"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "criterion_id", name="uq_eval_criterion"),
        CheckConstraint("score >= 0 AND score <= 10", name="ck_criterion_score_range"),
    )

    id = Column(Integer, primary_key=True)
    evaluation_id = Column(Integer, ForeignKey("evaluations.id", ondelete="CASCADE"), nullable=False)
    criterion_id = Column(Integer, ForeignKey("rubric_criteria.id", ondelete="CASCADE"), nullable=False)
    score = Column(Numeric(4, 2), nullable=False)
    comment = Column(String(500), nullable=True)

    evaluation = relationship("Evaluation", back_populates="scores")
    criterion = relationship("RubricCriterion")


class LeaderboardPublication(Base):
    __tablename__ = "leaderboard_publications"
    __table_args__ = (Index("ix_publication_active_track", "is_published", "track"),)

    id = Column(Integer, primary_key=True)
    track = Column(String(80), nullable=False)
    is_published = Column(Boolean, default=True, nullable=False)
    published_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    unpublished_at = Column(UTCDateTime(), nullable=True)

    entries = relationship(
        "LeaderboardEntry",
        back_populates="publication",
        cascade="all, delete-orphan",
        order_by="LeaderboardEntry.display_order",
    )


class LeaderboardEntry(Base):
    __tablename__ = "leaderboard_entries"
    __table_args__ = (
        UniqueConstraint("publication_id", "submission_id", name="uq_publication_submission"),
        Index("ix_leaderboard_publication_order", "publication_id", "display_order"),
        CheckConstraint("weighted_score >= 0 AND weighted_score <= 10", name="ck_leaderboard_score_range"),
    )

    id = Column(Integer, primary_key=True)
    publication_id = Column(
        Integer,
        ForeignKey("leaderboard_publications.id", ondelete="CASCADE"),
        nullable=False,
    )
    submission_id = Column(Integer, nullable=False)
    team_name = Column(String(120), nullable=False)
    weighted_score = Column(Numeric(4, 2), nullable=False)
    rank = Column(Integer, nullable=False)
    display_order = Column(Integer, nullable=False)

    publication = relationship("LeaderboardPublication", back_populates="entries")


# Project Studio workspace tables are deliberately separate from the legacy
# Mission 02 teams, submissions, and judging tables above. In particular,
# studio_rubric_criteria must not be confused with rubric_criteria, which is
# retained for historical hackathon evaluations.
class StudioProject(Base):
    __tablename__ = "studio_projects"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'archived')", name="ck_studio_project_status"),
        CheckConstraint(
            "academic_level IS NULL OR academic_level IN "
            "('high_school', 'undergraduate_year_1', 'undergraduate_year_2', "
            "'undergraduate_year_3', 'undergraduate_year_4', 'masters', 'phd')",
            name="ck_studio_project_academic_level",
        ),
        Index("ix_studio_projects_owner_status_updated", "owner_id", "status", "updated_at"),
    )

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title = Column(String(180), nullable=False)
    # Keep the legacy broad category field; project_type has a distinct meaning.
    category = Column(String(80), nullable=False)
    academic_level = Column(String(32), nullable=True)
    academic_period = Column(Text, nullable=True)
    domain = Column(String(120), nullable=True)
    project_type = Column(String(80), nullable=True)
    problem_statement = Column(Text, nullable=False)
    objectives = Column(Text, nullable=False)
    proposed_solution = Column(Text, nullable=False)
    technical_approach = Column(Text, nullable=True)
    constraints = Column(Text, nullable=True)
    evaluation_expectations = Column(Text, nullable=True)
    additional_context = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="active")
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)

    owner = relationship("User")
    members = relationship("StudioProjectMember", back_populates="project", passive_deletes=True)
    invitations = relationship("StudioProjectInvitation", back_populates="project", passive_deletes=True)
    versions = relationship("StudioProjectVersion", back_populates="project", passive_deletes=True)


class StudioProjectMember(Base):
    __tablename__ = "studio_project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_studio_project_member"),
        CheckConstraint("permission IN ('viewer', 'editor')", name="ck_studio_member_permission"),
        CheckConstraint("status IN ('active', 'revoked')", name="ck_studio_member_status"),
        Index("ix_studio_project_members_user_status", "user_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("studio_projects.id", ondelete="RESTRICT"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    permission = Column(String(20), nullable=False, default="viewer")
    status = Column(String(20), nullable=False, default="active")
    invited_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)

    project = relationship("StudioProject", back_populates="members")
    user = relationship("User", foreign_keys=[user_id])
    invited_by = relationship("User", foreign_keys=[invited_by_id])


class StudioProjectInvitation(Base):
    __tablename__ = "studio_project_invitations"
    __table_args__ = (
        CheckConstraint("permission IN ('viewer', 'editor')", name="ck_studio_invitation_permission"),
        CheckConstraint(
            "(accepted_at IS NULL AND accepted_user_id IS NULL) OR "
            "(accepted_at IS NOT NULL AND accepted_user_id IS NOT NULL)",
            name="ck_studio_invitation_acceptance_pair",
        ),
        CheckConstraint(
            "accepted_at IS NULL OR revoked_at IS NULL",
            name="ck_studio_invitation_not_accepted_and_revoked",
        ),
        UniqueConstraint("token_hash", name="uq_studio_invitation_token_hash"),
        Index("ix_studio_invitations_email_expiry", "invited_email", "expires_at"),
        Index("ix_studio_invitations_project_email", "project_id", "invited_email", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("studio_projects.id", ondelete="RESTRICT"), nullable=False)
    invited_email = Column(String(191), nullable=False)
    permission = Column(String(20), nullable=False)
    invited_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(UTCDateTime(), nullable=False)
    accepted_at = Column(UTCDateTime(), nullable=True)
    accepted_user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    revoked_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    last_sent_at = Column(UTCDateTime(), nullable=True)

    project = relationship("StudioProject", back_populates="invitations")
    invited_by = relationship("User", foreign_keys=[invited_by_id])
    accepted_user = relationship("User", foreign_keys=[accepted_user_id])


class StudentPasswordResetToken(Base):
    __tablename__ = "student_password_reset_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_student_password_reset_token_hash"),
        Index("ix_student_password_reset_user_expiry", "user_id", "expires_at"),
        CheckConstraint("used_at IS NULL OR revoked_at IS NULL", name="ck_student_reset_token_state"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(UTCDateTime(), nullable=False)
    used_at = Column(UTCDateTime(), nullable=True)
    revoked_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)


class StudioEmailVerificationToken(Base):
    __tablename__ = "studio_email_verification_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_studio_email_verification_token_hash"),
        Index("ix_studio_email_verification_user_expiry", "user_id", "expires_at"),
        CheckConstraint("used_at IS NULL OR revoked_at IS NULL", name="ck_studio_email_token_not_used_and_revoked"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(UTCDateTime(), nullable=False)
    used_at = Column(UTCDateTime(), nullable=True)
    revoked_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    user = relationship("User", back_populates="studio_email_verification_tokens")


class StudioProjectVersion(Base):
    __tablename__ = "studio_project_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "version_number", name="uq_studio_project_version_number"),
        UniqueConstraint("project_id", "id", name="uq_studio_project_version_project_id"),
        CheckConstraint("version_number > 0", name="ck_studio_project_version_positive"),
        CheckConstraint(
            "academic_level IS NULL OR academic_level IN "
            "('high_school', 'undergraduate_year_1', 'undergraduate_year_2', "
            "'undergraduate_year_3', 'undergraduate_year_4', 'masters', 'phd')",
            name="ck_studio_version_academic_level",
        ),
        Index("ix_studio_project_versions_project_created", "project_id", "created_at", "id"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("studio_projects.id", ondelete="RESTRICT"), nullable=False)
    version_number = Column(Integer, nullable=False)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title = Column(String(180), nullable=False)
    category = Column(String(80), nullable=False)
    problem_statement = Column(Text, nullable=False)
    objectives = Column(Text, nullable=False)
    proposed_solution = Column(Text, nullable=False)
    technical_approach = Column(Text, nullable=True)
    academic_level = Column(String(32), nullable=True)
    academic_period = Column(Text, nullable=True)
    domain = Column(String(120), nullable=True)
    project_type = Column(String(80), nullable=True)
    constraints = Column(Text, nullable=True)
    evaluation_expectations = Column(Text, nullable=True)
    additional_context = Column(Text, nullable=True)
    change_summary = Column(Text, nullable=True)
    # Existing versions become finalized when this column is added. New API
    # versions explicitly start as drafts and lock at finalization.
    is_finalized = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    finalized_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    project = relationship("StudioProject", back_populates="versions")
    created_by = relationship("User")
    documents = relationship("StudioProjectDocument", back_populates="version", passive_deletes=True)


class StudioProjectDocument(Base):
    __tablename__ = "studio_project_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_document_project_version",
            ondelete="RESTRICT",
        ),
        CheckConstraint("size_bytes > 0", name="ck_studio_document_positive_size"),
        CheckConstraint(
            "scan_status IN ('pending', 'clean', 'infected', 'failed', 'unscanned')",
            name="ck_studio_document_scan_status",
        ),
        UniqueConstraint("storage_key", name="uq_studio_document_storage_key"),
        Index("ix_studio_documents_version_scan", "version_id", "scan_status"),
        Index("ix_studio_documents_project_version", "project_id", "version_id"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, nullable=False)
    version_id = Column(Integer, nullable=False)
    uploaded_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    storage_key = Column(String(500), nullable=False)
    original_filename = Column(String(255), nullable=False)
    content_type = Column(String(160), nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    sha256 = Column(String(64), nullable=False)
    scan_status = Column(String(20), nullable=False, default="pending")
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    version = relationship("StudioProjectVersion", back_populates="documents")
    uploaded_by = relationship("User")
    extractions = relationship("StudioDocumentExtraction", back_populates="document", passive_deletes=True)


class StudioTextObject(Base):
    """Private UTF-8 document bytes stored with the application database."""

    __tablename__ = "studio_text_objects"
    storage_key = Column(String(500), primary_key=True)
    content = Column(LargeBinary().with_variant(MEDIUMBLOB(), "mysql"), nullable=False)


class StudioDocumentExtraction(Base):
    __tablename__ = "studio_document_extractions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'partial', 'failed', 'unsupported')",
            name="ck_studio_extraction_status",
        ),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="ck_studio_extraction_page_count"),
        Index("ix_studio_extractions_document_status", "document_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("studio_project_documents.id", ondelete="RESTRICT"), nullable=False)
    extractor_name = Column(String(80), nullable=False)
    extractor_version = Column(String(80), nullable=True)
    status = Column(String(20), nullable=False, default="queued")
    error_code = Column(String(80), nullable=True)
    error_summary = Column(Text, nullable=True)
    page_count = Column(Integer, nullable=True)
    extracted_text = Column(Text, nullable=True)
    started_at = Column(UTCDateTime(), nullable=True)
    completed_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    document = relationship("StudioProjectDocument", back_populates="extractions")
    blocks = relationship("StudioDocumentExtractionBlock", back_populates="extraction", passive_deletes=True)


class StudioDocumentExtractionBlock(Base):
    __tablename__ = "studio_document_extraction_blocks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["extraction_id"], ["studio_document_extractions.id"],
            name="fk_studio_extraction_block_run", ondelete="RESTRICT",
        ),
        UniqueConstraint("extraction_id", "block_order", name="uq_studio_extraction_block_order"),
        CheckConstraint("block_order >= 0", name="ck_studio_extraction_block_order"),
        CheckConstraint("page_number IS NULL OR page_number > 0", name="ck_studio_extraction_block_page"),
        CheckConstraint("source_start IS NULL OR source_start >= 0", name="ck_studio_extraction_block_source_start"),
        CheckConstraint("source_end IS NULL OR source_end >= source_start", name="ck_studio_extraction_block_source_range"),
        CheckConstraint(
            "block_type IN ('heading', 'paragraph', 'ordered_list', 'unordered_list', 'table', 'code', 'link', 'blockquote', 'page')",
            name="ck_studio_extraction_block_type",
        ),
        Index("ix_studio_extraction_blocks_run_order", "extraction_id", "block_order"),
    )

    id = Column(Integer, primary_key=True)
    extraction_id = Column(Integer, nullable=False)
    block_type = Column(String(24), nullable=False)
    block_order = Column(Integer, nullable=False)
    text = Column(Text, nullable=True)
    structured_content = Column(Text, nullable=True)
    page_number = Column(Integer, nullable=True)
    section_reference = Column(String(500), nullable=True)
    source_start = Column(Integer, nullable=True)
    source_end = Column(Integer, nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    extraction = relationship("StudioDocumentExtraction", back_populates="blocks")


class StudioProjectMilestone(Base):
    __tablename__ = "studio_project_milestones"
    __table_args__ = (
        CheckConstraint("status IN ('not_started', 'in_progress', 'completed')", name="ck_studio_milestone_status"),
        Index("ix_studio_milestones_project_status_due", "project_id", "status", "due_at"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("studio_projects.id", ondelete="RESTRICT"), nullable=False)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title = Column(String(180), nullable=False)
    description = Column(Text, nullable=True)
    due_at = Column(UTCDateTime(), nullable=True)
    status = Column(String(20), nullable=False, default="not_started")
    completed_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)

    project = relationship("StudioProject")
    created_by = relationship("User")


class StudioRubricVersion(Base):
    __tablename__ = "studio_rubric_versions"
    __table_args__ = (
        UniqueConstraint("name", "version_number", name="uq_studio_rubric_name_version"),
        CheckConstraint("version_number > 0", name="ck_studio_rubric_version_positive"),
        CheckConstraint("status IN ('draft', 'active', 'retired')", name="ck_studio_rubric_status"),
        Index("ix_studio_rubric_versions_status_effective", "status", "effective_at"),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    version_number = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="draft")
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    effective_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    created_by = relationship("User")
    criteria = relationship("StudioRubricCriterion", back_populates="rubric_version", passive_deletes=True)


class StudioRubricCriterion(Base):
    __tablename__ = "studio_rubric_criteria"
    __table_args__ = (
        UniqueConstraint("rubric_version_id", "key", name="uq_studio_rubric_criterion_key"),
        CheckConstraint("rating_min < rating_max", name="ck_studio_rubric_rating_range"),
        CheckConstraint("weight >= 0 AND weight <= 1", name="ck_studio_rubric_weight_range"),
        Index("ix_studio_rubric_criteria_order", "rubric_version_id", "display_order"),
    )

    id = Column(Integer, primary_key=True)
    rubric_version_id = Column(
        Integer,
        ForeignKey("studio_rubric_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    key = Column(String(80), nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    rating_min = Column(Numeric(7, 2), nullable=False, default=1)
    rating_max = Column(Numeric(7, 2), nullable=False, default=4)
    weight = Column(Numeric(7, 4), nullable=False)
    display_order = Column(Integer, nullable=False, default=0)
    is_required = Column(Boolean, nullable=False, default=True)

    rubric_version = relationship("StudioRubricVersion", back_populates="criteria")


class StudioEvaluation(Base):
    __tablename__ = "studio_evaluations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "project_version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_evaluation_project_version",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('processing', 'succeeded', 'partial', 'failed')",
            name="ck_studio_evaluation_status",
        ),
        CheckConstraint(
            "weighted_score IS NULL OR (weighted_score >= 1 AND weighted_score <= 4)",
            name="ck_studio_evaluation_weighted_score",
        ),
        Index("ix_studio_evaluations_project_version_created", "project_id", "project_version_id", "created_at"),
        Index("ix_studio_evaluations_status_created", "status", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, nullable=False)
    project_version_id = Column(Integer, nullable=False)
    rubric_version_id = Column(
        Integer, ForeignKey("studio_rubric_versions.id", ondelete="RESTRICT"), nullable=False
    )
    evaluator_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String(20), nullable=False, default="processing")
    provider_name = Column(String(80), nullable=True)
    model_name = Column(String(120), nullable=True)
    overall_feedback = Column(Text, nullable=True)
    weighted_score = Column(Numeric(7, 2), nullable=True)
    error_code = Column(String(80), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    completed_at = Column(UTCDateTime(), nullable=True)

    project_version = relationship("StudioProjectVersion")
    rubric_version = relationship("StudioRubricVersion")
    evaluator = relationship("User")
    criterion_results = relationship("StudioCriterionEvaluation", back_populates="evaluation", passive_deletes=True)
    evidence_references = relationship("StudioEvaluationEvidence", back_populates="evaluation", passive_deletes=True)


class StudioCriterionEvaluation(Base):
    __tablename__ = "studio_criterion_evaluations"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "rubric_criterion_id", name="uq_studio_evaluation_criterion"),
        CheckConstraint("rating_status IN ('scored', 'not_assessable')", name="ck_studio_criterion_rating_status"),
        CheckConstraint(
            "(rating_status = 'scored' AND score IS NOT NULL AND score >= 1 AND score <= 4) OR "
            "(rating_status = 'not_assessable' AND score IS NULL)",
            name="ck_studio_criterion_score_status",
        ),
        Index("ix_studio_criterion_evaluations_evaluation", "evaluation_id"),
    )

    id = Column(Integer, primary_key=True)
    evaluation_id = Column(Integer, ForeignKey("studio_evaluations.id", ondelete="RESTRICT"), nullable=False)
    rubric_criterion_id = Column(Integer, ForeignKey("studio_rubric_criteria.id", ondelete="RESTRICT"), nullable=False)
    rating_status = Column(String(20), nullable=False)
    score = Column(Numeric(7, 2), nullable=True)
    explanation = Column(Text, nullable=False)
    strengths = Column(Text, nullable=False)
    weaknesses = Column(Text, nullable=False)
    recommendations = Column(Text, nullable=False)
    missing_evidence = Column(Text, nullable=False)

    evaluation = relationship("StudioEvaluation", back_populates="criterion_results")
    rubric_criterion = relationship("StudioRubricCriterion")
    evidence_references = relationship("StudioEvaluationEvidence", back_populates="criterion_result", passive_deletes=True)


class StudioEvaluationEvidence(Base):
    __tablename__ = "studio_evaluation_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "project_version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_evidence_project_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "evaluation_id", "criterion_evaluation_id", "block_id", name="uq_studio_evaluation_evidence_block"
        ),
        CheckConstraint("relationship_type IN ('supports', 'contradicts', 'context')", name="ck_studio_evidence_relationship"),
        Index("ix_studio_evidence_evaluation", "evaluation_id"),
        Index("ix_studio_evidence_source", "document_id", "extraction_id", "block_id"),
    )

    id = Column(Integer, primary_key=True)
    evaluation_id = Column(Integer, ForeignKey("studio_evaluations.id", ondelete="RESTRICT"), nullable=False)
    criterion_evaluation_id = Column(
        Integer, ForeignKey("studio_criterion_evaluations.id", ondelete="RESTRICT"), nullable=True
    )
    project_id = Column(Integer, nullable=False)
    project_version_id = Column(Integer, nullable=False)
    document_id = Column(Integer, ForeignKey("studio_project_documents.id", ondelete="RESTRICT"), nullable=False)
    extraction_id = Column(Integer, ForeignKey("studio_document_extractions.id", ondelete="RESTRICT"), nullable=False)
    block_id = Column(Integer, ForeignKey("studio_document_extraction_blocks.id", ondelete="RESTRICT"), nullable=False)
    relationship_type = Column(String(20), nullable=False)

    evaluation = relationship("StudioEvaluation", back_populates="evidence_references")
    criterion_result = relationship("StudioCriterionEvaluation", back_populates="evidence_references")
    document = relationship("StudioProjectDocument")
    extraction = relationship("StudioDocumentExtraction")
    block = relationship("StudioDocumentExtractionBlock")


class StudioRecommendation(Base):
    """Immutable, evaluation-bound improvement guidance for a project version."""

    __tablename__ = "studio_recommendations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "project_version_id"],
            ["studio_project_versions.project_id", "studio_project_versions.id"],
            name="fk_studio_recommendation_project_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "evaluation_id", "criterion_evaluation_id", "recommendation_order",
            name="uq_studio_recommendation_order",
        ),
        CheckConstraint("priority IN ('low', 'medium', 'high')", name="ck_studio_recommendation_priority"),
        CheckConstraint("priority_score >= 0 AND priority_score <= 1", name="ck_studio_recommendation_priority_score"),
        Index("ix_studio_recommendations_project_created", "project_id", "created_at"),
        Index("ix_studio_recommendations_evaluation", "evaluation_id", "criterion_key"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, nullable=False)
    project_version_id = Column(Integer, nullable=False)
    evaluation_id = Column(Integer, ForeignKey("studio_evaluations.id", ondelete="RESTRICT"), nullable=False)
    criterion_evaluation_id = Column(
        Integer, ForeignKey("studio_criterion_evaluations.id", ondelete="RESTRICT"), nullable=False
    )
    criterion_key = Column(String(80), nullable=False)
    recommendation_order = Column(Integer, nullable=False)
    title = Column(String(180), nullable=False)
    action = Column(Text, nullable=False)
    rationale = Column(Text, nullable=False)
    expected_outcome = Column(Text, nullable=False)
    priority = Column(String(20), nullable=False)
    priority_score = Column(Numeric(7, 4), nullable=False)
    academic_level = Column(String(32), nullable=True)
    context_basis = Column(Text, nullable=False)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    evaluation = relationship("StudioEvaluation")
    criterion_evaluation = relationship("StudioCriterionEvaluation")
    evidence_references = relationship("StudioRecommendationEvidence", back_populates="recommendation", passive_deletes=True)


class StudioRecommendationEvidence(Base):
    __tablename__ = "studio_recommendation_evidence"
    __table_args__ = (
        UniqueConstraint("recommendation_id", "evaluation_evidence_id", name="uq_studio_recommendation_evidence"),
        Index("ix_studio_recommendation_evidence_evidence", "evaluation_evidence_id"),
    )

    id = Column(Integer, primary_key=True)
    recommendation_id = Column(
        Integer, ForeignKey("studio_recommendations.id", ondelete="RESTRICT"), nullable=False
    )
    evaluation_evidence_id = Column(
        Integer, ForeignKey("studio_evaluation_evidence.id", ondelete="RESTRICT"), nullable=False
    )

    recommendation = relationship("StudioRecommendation", back_populates="evidence_references")
    evaluation_evidence = relationship("StudioEvaluationEvidence")


class StudioImprovementTask(Base):
    __tablename__ = "studio_improvement_tasks"
    __table_args__ = (
        CheckConstraint("priority IN ('low', 'medium', 'high')", name="ck_studio_task_priority"),
        CheckConstraint("status IN ('pending', 'in_progress', 'completed')", name="ck_studio_task_status"),
        CheckConstraint(
            "(status = 'completed' AND completed_at IS NOT NULL) OR "
            "(status <> 'completed' AND completed_at IS NULL)",
            name="ck_studio_task_completion_timestamp",
        ),
        Index("ix_studio_tasks_project_status_created", "project_id", "status", "created_at"),
        Index("ix_studio_tasks_recommendation", "recommendation_id"),
    )

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("studio_projects.id", ondelete="RESTRICT"), nullable=False)
    recommendation_id = Column(Integer, ForeignKey("studio_recommendations.id", ondelete="RESTRICT"), nullable=True)
    evaluation_id = Column(Integer, ForeignKey("studio_evaluations.id", ondelete="RESTRICT"), nullable=True)
    criterion_evaluation_id = Column(
        Integer, ForeignKey("studio_criterion_evaluations.id", ondelete="RESTRICT"), nullable=True
    )
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title = Column(String(180), nullable=False)
    description = Column(Text, nullable=False)
    priority = Column(String(20), nullable=False, default="medium")
    status = Column(String(20), nullable=False, default="pending")
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
    completed_at = Column(UTCDateTime(), nullable=True)

    project = relationship("StudioProject")
    recommendation = relationship("StudioRecommendation")
    evaluation = relationship("StudioEvaluation")
    criterion_evaluation = relationship("StudioCriterionEvaluation")
    created_by = relationship("User")
    history = relationship("StudioImprovementTaskEvent", back_populates="task", passive_deletes=True)


class StudioImprovementTaskEvent(Base):
    __tablename__ = "studio_improvement_task_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('created', 'title_changed', 'description_changed', 'priority_changed', 'status_changed')",
            name="ck_studio_task_event_type",
        ),
        Index("ix_studio_task_events_task_created", "task_id", "created_at", "id"),
    )

    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("studio_improvement_tasks.id", ondelete="RESTRICT"), nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    event_type = Column(String(32), nullable=False)
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    task = relationship("StudioImprovementTask", back_populates="history")
    actor = relationship("User")
