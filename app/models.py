import enum
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from app.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class UserRole(str, enum.Enum):
    PARTICIPANT = "participant"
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

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    email = Column(String(191), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(Enum(UserRole), default=UserRole.PARTICIPANT, nullable=False)
    avatar_url = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    team_memberships = relationship("TeamMember", back_populates="user", cascade="all, delete-orphan")
    judge_assignments = relationship("JudgeAssignment", back_populates="judge", cascade="all, delete-orphan")


# 2. Teams (Clans)
class Team(Base):
    __tablename__ = "teams"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), unique=True, nullable=False)
    track = Column(String(80), nullable=False, default="Open Innovation")
    kamon_symbol = Column(String(50), nullable=False, default="mitsudomoe")
    invite_code = Column(String(16), unique=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    members = relationship("TeamMember", back_populates="team", cascade="all, delete-orphan")
    submission = relationship("Submission", back_populates="team", uselist=False, cascade="all, delete-orphan")


class TeamMember(Base):
    __tablename__ = "team_members"
    __table_args__ = (UniqueConstraint("team_id", "user_id", name="uq_team_user"),)

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_in_team = Column(String(80), default="Builder")
    joined_at = Column(DateTime(timezone=True), default=utcnow)

    team = relationship("Team", back_populates="members")
    user = relationship("User", back_populates="team_memberships")


# 3. Mission Scrolls (Project Submissions)
class Submission(Base):
    __tablename__ = "submissions"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), unique=True, nullable=False)
    title = Column(String(180), nullable=False)
    tagline = Column(String(280), nullable=False)
    description = Column(Text, nullable=False)
    tech_stack = Column(String(300), nullable=True)
    repo_url = Column(String(500), nullable=False)
    demo_url = Column(String(500), nullable=True)
    document_url = Column(String(500), nullable=True)
    status = Column(Enum(SubmissionStatus), default=SubmissionStatus.DRAFT, nullable=False)
    seal_hash = Column(String(32), nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    team = relationship("Team", back_populates="submission")
    assignments = relationship("JudgeAssignment", back_populates="submission", cascade="all, delete-orphan")


# 4. Custom Rubric Criteria
class RubricCriterion(Base):
    __tablename__ = "rubric_criteria"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    max_score = Column(Integer, default=10, nullable=False)
    weight = Column(Float, default=1.0, nullable=False)
    display_order = Column(Integer, default=0, nullable=False)


# 5. Judge Assignments & Evaluations (Review Chamber)
class JudgeAssignment(Base):
    __tablename__ = "judge_assignments"
    __table_args__ = (UniqueConstraint("judge_id", "submission_id", name="uq_judge_submission"),)

    id = Column(Integer, primary_key=True, index=True)
    judge_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    submission_id = Column(Integer, ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False)
    status = Column(Enum(AssignmentStatus), default=AssignmentStatus.PENDING, nullable=False)
    assigned_at = Column(DateTime(timezone=True), default=utcnow)

    judge = relationship("User", back_populates="judge_assignments")
    submission = relationship("Submission", back_populates="assignments")
    evaluation = relationship("Evaluation", back_populates="assignment", uselist=False, cascade="all, delete-orphan")


class Evaluation(Base):
    __tablename__ = "evaluations"

    id = Column(Integer, primary_key=True, index=True)
    assignment_id = Column(Integer, ForeignKey("judge_assignments.id", ondelete="CASCADE"), unique=True, nullable=False)
    overall_feedback = Column(Text, nullable=True)
    private_notes = Column(Text, nullable=True)
    total_weighted_score = Column(Float, default=0.0, nullable=False)
    is_finalized = Column(Boolean, default=True, nullable=False)
    evaluated_at = Column(DateTime(timezone=True), default=utcnow)

    assignment = relationship("JudgeAssignment", back_populates="evaluation")
    scores = relationship("CriterionScore", back_populates="evaluation", cascade="all, delete-orphan")


class CriterionScore(Base):
    __tablename__ = "criterion_scores"
    __table_args__ = (UniqueConstraint("evaluation_id", "criterion_id", name="uq_eval_criterion"),)

    id = Column(Integer, primary_key=True, index=True)
    evaluation_id = Column(Integer, ForeignKey("evaluations.id", ondelete="CASCADE"), nullable=False)
    criterion_id = Column(Integer, ForeignKey("rubric_criteria.id", ondelete="CASCADE"), nullable=False)
    score = Column(Float, nullable=False)
    comment = Column(String(500), nullable=True)

    evaluation = relationship("Evaluation", back_populates="scores")
    criterion = relationship("RubricCriterion")