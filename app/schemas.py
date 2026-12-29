from decimal import Decimal
from datetime import datetime, timezone
from typing import Any, List, Literal, Optional
from enum import Enum
from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, StrictInt, field_serializer, field_validator, model_validator
from app.models import AssignmentStatus, SubmissionStatus, UserRole


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @field_serializer("*", when_used="json")
    def serialize_utc_datetime(self, value):
        if isinstance(value, datetime):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("API timestamps must be timezone-aware")
            return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return value


class UserRegister(APIModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)
    # Retained as an ignored compatibility input; registration always creates
    # a Student and cannot select an elevated or legacy role.
    role: UserRole = UserRole.STUDENT

    @field_validator("full_name", "email", mode="before")
    @classmethod
    def trim_registration_identity(cls, value):
        return value.strip() if isinstance(value, str) else value


class UserLogin(APIModel):
    email: EmailStr
    password: str


class UserOut(APIModel):
    id: int
    full_name: str
    email: EmailStr
    role: UserRole
    avatar_url: Optional[str] = None
    created_at: datetime
    email_verified_at: Optional[datetime] = None

class TokenResponse(APIModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut

# --- Team (Clan) Schemas ---
class TeamCreate(APIModel):
    name: str = Field(..., min_length=2, max_length=120)
    track: str = Field(default="Open Innovation", min_length=2, max_length=80)
    kamon_symbol: str = Field(default="mitsudomoe", min_length=2, max_length=50)
    role_in_team: str = Field(default="Lead", min_length=2, max_length=80)


class TeamJoin(APIModel):
    invite_code: str = Field(..., min_length=4, max_length=16)
    role_in_team: str = Field(default="Builder", min_length=2, max_length=80)


class TeamMemberOut(APIModel):
    user_id: int
    full_name: str
    email: EmailStr
    role_in_team: str
    joined_at: datetime


class TeamOut(APIModel):
    id: int
    name: str
    track: str
    kamon_symbol: str
    invite_code: str
    created_by: int
    created_at: datetime
    members: List[TeamMemberOut] = []

# --- Mission Scroll (Submission) Schemas ---
class SubmissionUpsert(APIModel):
    team_id: int
    title: str = Field(..., min_length=3, max_length=180)
    tagline: str = Field(..., min_length=5, max_length=280)
    description: str = Field(..., min_length=10)
    tech_stack: Optional[str] = Field(default=None, max_length=300)
    repo_url: HttpUrl
    demo_url: Optional[HttpUrl] = None


class SubmissionOut(APIModel):
    id: int
    team_id: int
    team_name: str
    track: str
    kamon_symbol: str
    title: str
    tagline: str
    description: str
    tech_stack: Optional[str]
    repo_url: str
    demo_url: Optional[str]
    document_url: Optional[str]
    status: SubmissionStatus
    seal_hash: Optional[str]
    submitted_at: Optional[datetime]
    updated_at: datetime

class AssignmentCreate(APIModel):
    submission_id: int = Field(..., gt=0)
    judge_id: int = Field(..., gt=0)


class AssignmentJudgeOut(APIModel):
    id: int
    full_name: str
    email: EmailStr


class AdminJudgeOut(APIModel):
    id: int
    full_name: str
    email: EmailStr


class AdminAssignmentOut(APIModel):
    id: int
    judge: AssignmentJudgeOut
    submission: SubmissionOut
    status: AssignmentStatus
    assigned_at: datetime


class JudgeAssignmentOut(APIModel):
    id: int
    submission: SubmissionOut
    status: AssignmentStatus
    assigned_at: datetime


class EvaluationScoreCreate(APIModel):
    criterion_name: str = Field(..., min_length=1, max_length=100)
    score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("10"), max_digits=4, decimal_places=2)


class EvaluationCreate(APIModel):
    overall_feedback: str = Field(..., min_length=1, max_length=10000)
    scores: list[EvaluationScoreCreate] = Field(..., min_length=4, max_length=4)

    @field_validator("overall_feedback")
    @classmethod
    def feedback_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Feedback cannot be blank.")
        return value


class EvaluationScoreOut(APIModel):
    criterion_id: int
    criterion_name: str
    score: float
    weight: float


class EvaluationOut(APIModel):
    id: int
    assignment_id: int
    scores: list[EvaluationScoreOut]
    weighted_score: float
    overall_feedback: str
    evaluated_at: Optional[datetime]


class AdminEvaluationOut(APIModel):
    id: int
    submission_id: int
    judge_id: int
    is_finalized: bool
    scores: list[EvaluationScoreOut]
    weighted_score: float
    overall_feedback: str
    evaluated_at: Optional[datetime]


class LeaderboardEntryOut(APIModel):
    submission_id: int
    team_name: str
    track: str
    weighted_score: float
    rank: int


class PublicLeaderboardOut(APIModel):
    published: bool
    results: list[LeaderboardEntryOut]


class LeaderboardActionOut(APIModel):
    published: bool
    tracks: list[str]
    publication_ids: list[int]
    entry_count: int
    action_at: datetime


class StudioAcademicLevel(str, Enum):
    HIGH_SCHOOL = "high_school"
    UNDERGRADUATE_YEAR_1 = "undergraduate_year_1"
    UNDERGRADUATE_YEAR_2 = "undergraduate_year_2"
    UNDERGRADUATE_YEAR_3 = "undergraduate_year_3"
    UNDERGRADUATE_YEAR_4 = "undergraduate_year_4"
    MASTERS = "masters"
    PHD = "phd"


class StudioObjective(APIModel):
    text: str = Field(..., min_length=1, max_length=500)
    success_criteria: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("text")
    @classmethod
    def objective_text_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Objective text cannot be blank.")
        return value

    @field_validator("success_criteria")
    @classmethod
    def clean_success_criteria(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if any(not value or len(value) > 300 for value in cleaned):
            raise ValueError("Success criteria must contain 1 to 300 non-blank characters.")
        return cleaned


class StudioAcademicPeriod(APIModel):
    year_label: str | None = Field(default=None, min_length=1, max_length=24)
    semester_or_term: str | None = Field(default=None, min_length=1, max_length=40)

    @field_validator("year_label", "semester_or_term")
    @classmethod
    def period_values_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Academic period values cannot be blank.")
        return value


def _clean_text_list(values: list[str] | None, label: str) -> list[str] | None:
    if values is None:
        return None
    cleaned = [value.strip() for value in values]
    if any(not value or len(value) > 1000 for value in cleaned):
        raise ValueError(f"{label} entries must contain 1 to 1000 non-blank characters.")
    return cleaned


class StudioProjectCreate(APIModel):
    title: str = Field(..., min_length=3, max_length=180)
    category: str = Field(..., min_length=2, max_length=80)
    academic_level: StudioAcademicLevel
    academic_period: StudioAcademicPeriod | None = None
    domain: str = Field(..., min_length=2, max_length=120)
    project_type: str = Field(..., min_length=2, max_length=80)
    problem_statement: str = Field(..., min_length=10, max_length=20000)
    objectives: list[StudioObjective] = Field(..., min_length=1, max_length=20)
    proposed_solution: str = Field(..., min_length=10, max_length=20000)
    technical_approach: str | None = Field(default=None, max_length=20000)
    constraints: list[str] | None = Field(default=None, max_length=20)
    evaluation_expectations: list[str] | None = Field(default=None, max_length=20)
    additional_context: dict[str, str] | None = Field(default=None, max_length=20)

    @field_validator("title", "category", "domain", "project_type", "problem_statement", "proposed_solution", "technical_approach", mode="before")
    @classmethod
    def trim_required_and_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Text fields cannot be blank.")
        return value

    @field_validator("constraints")
    @classmethod
    def validate_constraints(cls, values: list[str] | None) -> list[str] | None:
        return _clean_text_list(values, "Constraint")

    @field_validator("evaluation_expectations")
    @classmethod
    def validate_expectations(cls, values: list[str] | None) -> list[str] | None:
        return _clean_text_list(values, "Evaluation expectation")

    @field_validator("additional_context")
    @classmethod
    def validate_additional_context(cls, values: dict[str, str] | None) -> dict[str, str] | None:
        if values is None:
            return None
        result = {}
        for key, value in values.items():
            clean_key, clean_value = key.strip(), value.strip()
            if not clean_key or len(clean_key) > 64 or not clean_value or len(clean_value) > 1000:
                raise ValueError("Additional context keys and values must be non-blank and within length limits.")
            result[clean_key] = clean_value
        return result


class StudioProjectUpdate(APIModel):
    title: str | None = Field(default=None, min_length=3, max_length=180)
    category: str | None = Field(default=None, min_length=2, max_length=80)
    academic_level: StudioAcademicLevel | None = None
    academic_period: StudioAcademicPeriod | None = None
    domain: str | None = Field(default=None, min_length=2, max_length=120)
    project_type: str | None = Field(default=None, min_length=2, max_length=80)
    problem_statement: str | None = Field(default=None, min_length=10, max_length=20000)
    objectives: list[StudioObjective] | None = Field(default=None, min_length=1, max_length=20)
    proposed_solution: str | None = Field(default=None, min_length=10, max_length=20000)
    technical_approach: str | None = Field(default=None, max_length=20000)
    constraints: list[str] | None = Field(default=None, max_length=20)
    evaluation_expectations: list[str] | None = Field(default=None, max_length=20)
    additional_context: dict[str, str] | None = Field(default=None, max_length=20)

    @field_validator("title", "category", "domain", "project_type", "problem_statement", "proposed_solution", "technical_approach", mode="before")
    @classmethod
    def trim_update_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Text fields cannot be blank.")
        return value

    @field_validator("constraints")
    @classmethod
    def validate_update_constraints(cls, values: list[str] | None) -> list[str] | None:
        return _clean_text_list(values, "Constraint")

    @field_validator("evaluation_expectations")
    @classmethod
    def validate_update_expectations(cls, values: list[str] | None) -> list[str] | None:
        return _clean_text_list(values, "Evaluation expectation")

    @field_validator("additional_context")
    @classmethod
    def validate_update_additional_context(cls, values: dict[str, str] | None) -> dict[str, str] | None:
        if values is None:
            return None
        cleaned: dict[str, str] = {}
        for key, value in values.items():
            clean_key, clean_value = key.strip(), value.strip()
            if not clean_key or len(clean_key) > 64 or not clean_value or len(clean_value) > 1000:
                raise ValueError("Additional context keys and values must be non-blank and within length limits.")
            cleaned[clean_key] = clean_value
        return cleaned


class StudioProjectOut(APIModel):
    id: int
    owner_id: int
    title: str
    category: str
    academic_level: StudioAcademicLevel | None
    academic_period: StudioAcademicPeriod | None
    domain: str | None
    project_type: str | None
    problem_statement: str
    objectives: list[StudioObjective] | list[dict[str, Any]] | str
    proposed_solution: str
    technical_approach: str | None
    constraints: list[str] | None
    evaluation_expectations: list[str] | None
    additional_context: dict[str, str] | None
    status: str
    permission: str
    created_at: datetime
    updated_at: datetime


class StudioMemberOut(APIModel):
    id: int
    user_id: int
    full_name: str
    email: EmailStr
    permission: str
    status: str
    created_at: datetime


class StudioInvitationCreate(APIModel):
    email: EmailStr
    permission: str

    @field_validator("email")
    @classmethod
    def normalize_invited_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("permission")
    @classmethod
    def supported_invitation_permission(cls, value: str) -> str:
        if value not in {"viewer", "editor"}:
            raise ValueError("Invitation permission must be viewer or editor.")
        return value


class StudioInvitationOut(APIModel):
    id: int
    project_id: int
    email: EmailStr
    permission: str
    expires_at: datetime
    invitation_url: str
    email_sent: bool = False


class StudioVersionCreate(APIModel):
    change_summary: str | None = Field(default=None, max_length=5000)

    @field_validator("change_summary", mode="before")
    @classmethod
    def clean_version_summary(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Change summary cannot be blank when provided.")
        return value


class StudioVersionOut(APIModel):
    id: int
    project_id: int
    version_number: int
    created_by_id: int
    title: str
    category: str
    academic_level: StudioAcademicLevel | None
    academic_period: StudioAcademicPeriod | None
    domain: str | None
    project_type: str | None
    problem_statement: str
    objectives: list[StudioObjective] | list[dict[str, Any]] | str
    proposed_solution: str
    technical_approach: str | None
    constraints: list[str] | None
    evaluation_expectations: list[str] | None
    additional_context: dict[str, str] | None
    change_summary: str | None
    is_finalized: bool
    finalized_at: datetime | None
    created_at: datetime


class StudioDocumentOut(APIModel):
    id: int
    project_id: int
    version_id: int
    uploaded_by_id: int
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    scan_status: str
    created_at: datetime
    evidence_locator: str


class StudioExtractionBlockOut(APIModel):
    id: int
    extraction_id: int
    document_id: int
    project_id: int
    version_id: int
    block_type: str
    block_order: int
    text: str | None
    structured_content: dict[str, Any] | list[Any] | None
    page_number: int | None
    section_reference: str | None
    source_start: int | None
    source_end: int | None


class StudioDocumentExtractionOut(APIModel):
    id: int
    document_id: int
    project_id: int
    version_id: int
    extractor_name: str
    extractor_version: str | None
    status: str
    error_code: str | None
    error_summary: str | None
    page_count: int | None
    extracted_text: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    blocks: list[StudioExtractionBlockOut]


class StudioEvaluationCreate(APIModel):
    rubric_version_id: int | None = Field(default=None, gt=0)


class StudioRubricCriterionOut(APIModel):
    id: int
    key: str
    name: str
    description: str
    rating_min: Decimal
    rating_max: Decimal
    weight: Decimal
    display_order: int
    is_required: bool


class StudioRubricVersionOut(APIModel):
    id: int
    name: str
    version_number: int
    status: str
    effective_at: datetime | None
    criteria: list[StudioRubricCriterionOut]


class StudioEvaluationEvidenceOut(APIModel):
    id: int
    criterion_evaluation_id: int | None
    document_id: int
    extraction_id: int
    block_id: int
    relationship_type: str
    original_filename: str
    page_number: int | None
    section_reference: str | None
    source_start: int | None
    source_end: int | None


class StudioCriterionEvaluationOut(APIModel):
    id: int
    rubric_criterion_id: int
    criterion_key: str
    criterion_name: str
    weight: Decimal
    rating_status: str
    score: Decimal | None
    explanation: str
    strengths: list[str]
    weaknesses: list[str]
    recommendations: list[str]
    missing_evidence: list[str]
    evidence: list[StudioEvaluationEvidenceOut]


class StudioEvaluationOut(APIModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: int
    project_id: int
    project_version_id: int
    rubric_version_id: int
    evaluator_id: int
    status: str
    provider_name: str | None
    model_name: str | None
    is_advisory: bool
    overall_feedback: str | None
    weighted_score: Decimal | None
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None
    criteria: list[StudioCriterionEvaluationOut]
    evidence: list[StudioEvaluationEvidenceOut]


class StudioRecommendationEvidenceOut(APIModel):
    evaluation_evidence_id: int
    document_id: int
    extraction_id: int
    block_id: int
    original_filename: str
    page_number: int | None
    section_reference: str | None
    source_start: int | None
    source_end: int | None


class StudioRecommendationOut(APIModel):
    id: int
    project_id: int
    project_version_id: int
    evaluation_id: int
    criterion_evaluation_id: int
    criterion_key: str
    recommendation_order: int
    title: str
    action: str
    rationale: str
    expected_outcome: str
    priority: str
    priority_score: Decimal
    academic_level: str | None
    context_basis: dict[str, Any]
    created_at: datetime
    evidence: list[StudioRecommendationEvidenceOut]


class StudioRecommendationBundleOut(APIModel):
    project_id: int
    project_version_id: int
    evaluation_id: int
    recommendations: list[StudioRecommendationOut]


class StudioImprovementTaskCreate(APIModel):
    title: str = Field(..., min_length=3, max_length=180)
    description: str = Field(..., min_length=3, max_length=12000)
    priority: str = "medium"
    status: str = "pending"
    recommendation_id: int | None = Field(default=None, gt=0)
    evaluation_id: int | None = Field(default=None, gt=0)
    criterion_evaluation_id: int | None = Field(default=None, gt=0)

    @field_validator("title", "description", mode="before")
    @classmethod
    def trim_task_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("priority")
    @classmethod
    def valid_task_priority(cls, value: str) -> str:
        if value not in {"low", "medium", "high"}:
            raise ValueError("Priority must be low, medium or high.")
        return value

    @field_validator("status")
    @classmethod
    def valid_task_status(cls, value: str) -> str:
        if value not in {"pending", "in_progress", "completed"}:
            raise ValueError("Status must be pending, in_progress or completed.")
        return value


class StudioImprovementTaskFromRecommendation(APIModel):
    title: str | None = Field(default=None, min_length=3, max_length=180)
    description: str | None = Field(default=None, min_length=3, max_length=12000)
    priority: str | None = None

    @field_validator("title", "description", mode="before")
    @classmethod
    def trim_optional_task_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("priority")
    @classmethod
    def valid_optional_task_priority(cls, value: str | None) -> str | None:
        if value is not None and value not in {"low", "medium", "high"}:
            raise ValueError("Priority must be low, medium or high.")
        return value


class StudioImprovementTaskUpdate(APIModel):
    title: str | None = Field(default=None, min_length=3, max_length=180)
    description: str | None = Field(default=None, min_length=3, max_length=12000)
    priority: str | None = None
    status: str | None = None

    @field_validator("title", "description", mode="before")
    @classmethod
    def trim_optional_task_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("priority")
    @classmethod
    def valid_optional_task_priority(cls, value: str | None) -> str | None:
        if value is not None and value not in {"low", "medium", "high"}:
            raise ValueError("Priority must be low, medium or high.")
        return value

    @field_validator("status")
    @classmethod
    def valid_optional_task_status(cls, value: str | None) -> str | None:
        if value is not None and value not in {"pending", "in_progress", "completed"}:
            raise ValueError("Status must be pending, in_progress or completed.")
        return value


class StudioImprovementTaskEventOut(APIModel):
    id: int
    source_task_id: int | None = None
    actor_id: int
    event_type: str
    old_value: str | None
    new_value: str | None
    created_at: datetime


class StudioImprovementTaskOut(APIModel):
    id: int
    project_id: int
    recommendation_id: int | None
    evaluation_id: int | None
    criterion_evaluation_id: int | None
    created_by_id: int
    title: str
    description: str
    priority: str
    status: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    linked_record_count: int = 1
    status_conflict: bool = False
    history: list[StudioImprovementTaskEventOut]


class StudioProgressEvaluationOut(APIModel):
    evaluation_id: int
    project_version_id: int
    version_number: int
    rubric_version_id: int
    status: str
    weighted_score: Decimal | None
    created_at: datetime
    completed_at: datetime | None


class StudioCriterionProgressObservationOut(APIModel):
    evaluation_id: int
    project_version_id: int
    version_number: int
    rubric_version_id: int
    rating_status: str
    score: Decimal | None


class StudioCriterionProgressOut(APIModel):
    criterion_key: str
    criterion_name: str
    trend: str
    previous_score: Decimal | None
    latest_score: Decimal | None
    score_change: Decimal | None
    observations: list[StudioCriterionProgressObservationOut]


class StudioProgressTaskItemOut(APIModel):
    task_id: int
    title: str
    priority: str
    status: str
    recommendation_id: int | None
    criterion_evaluation_id: int | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class StudioProgressTaskStatusEventOut(APIModel):
    event_id: int
    task_id: int
    task_title: str
    actor_id: int
    old_status: str | None
    new_status: str | None
    created_at: datetime


class StudioProgressRecurringCriterionOut(APIModel):
    criterion_key: str
    criterion_name: str
    rubric_version_id: int
    weak_evaluation_count: int
    evaluation_ids: list[int]


class StudioProgressAttentionCriterionOut(APIModel):
    criterion_key: str
    criterion_name: str
    latest_evaluation_id: int
    latest_project_version_id: int
    rating_status: str
    score: Decimal | None
    missing_evidence: list[str]


class StudioProgressRecommendationOut(APIModel):
    recommendation_id: int
    evaluation_id: int
    project_version_id: int
    criterion_key: str
    title: str
    priority: str
    addressed_by_completed_task: bool


class StudioProjectProgressOut(APIModel):
    project_id: int
    evaluation_history: list[StudioProgressEvaluationOut]
    latest_score: Decimal | None
    previous_score: Decimal | None
    score_change: Decimal | None
    score_comparison_available: bool
    criterion_progress: list[StudioCriterionProgressOut]
    tasks_total: int
    tasks_pending: int
    tasks_in_progress: int
    tasks_completed: int
    completed_tasks: list[StudioProgressTaskItemOut]
    outstanding_tasks: list[StudioProgressTaskItemOut]
    task_status_change_count: int
    task_status_change_counts: dict[str, int]
    recent_task_status_changes: list[StudioProgressTaskStatusEventOut]
    recommendations_total: int
    recommendations_addressed: int
    recommendations_unresolved: int
    recommendations: list[StudioProgressRecommendationOut]
    recurring_weak_criteria: list[StudioProgressRecurringCriterionOut]
    criteria_requiring_attention: list[StudioProgressAttentionCriterionOut]


class StudioProviderEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    block_id: int = Field(..., gt=0)
    relationship_type: Literal["supports", "contradicts", "context"]

    @field_validator("relationship_type")
    @classmethod
    def valid_evidence_relationship(cls, value: str) -> str:
        if value not in {"supports", "contradicts", "context"}:
            raise ValueError("Evidence relationship must be supports, contradicts or context.")
        return value


class StudioProviderCriterionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion_key: str = Field(..., min_length=1, max_length=80)
    rating_status: Literal["scored", "not_assessable"]
    score: StrictInt | None = Field(default=None, ge=1, le=4)
    explanation: str = Field(..., min_length=1, max_length=12000)
    strengths: list[str] = Field(default_factory=list, max_length=20)
    weaknesses: list[str] = Field(default_factory=list, max_length=20)
    recommendations: list[str] = Field(default_factory=list, max_length=20)
    missing_evidence: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[StudioProviderEvidence] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_rating_pair(self):
        if self.rating_status == "scored" and self.score is None:
            raise ValueError("A scored criterion requires a score.")
        if self.rating_status == "scored" and not self.evidence and not self.missing_evidence:
            raise ValueError("A criterion without extracted evidence must disclose that limitation.")
        if self.rating_status == "not_assessable":
            if self.score is not None or not self.missing_evidence:
                raise ValueError("Not-assessable criteria require missing-evidence reasons and no score.")
        elif self.rating_status != "scored":
            raise ValueError("Unsupported criterion rating status.")
        block_ids = [reference.block_id for reference in self.evidence]
        if len(block_ids) != len(set(block_ids)):
            raise ValueError("A criterion cannot repeat the same evidence block.")
        return self


class StudioProviderEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    overall_feedback: str = Field(..., min_length=1, max_length=20000)
    criteria: list[StudioProviderCriterionResult] = Field(..., min_length=1, max_length=32)


class StudioInvitationAccept(APIModel):
    token: str = Field(..., min_length=32, max_length=256)


class EmailVerificationConfirm(APIModel):
    token: str = Field(..., min_length=32, max_length=256)


class EmailVerificationStatus(APIModel):
    message: str
    email_verified: bool


class StudentPasswordResetRequest(APIModel):
    email: EmailStr


class StudentPasswordResetConfirm(APIModel):
    token: str = Field(..., min_length=32, max_length=256)
    password: str = Field(..., min_length=1, max_length=128)
    confirm_password: str = Field(..., min_length=1, max_length=128)

    @model_validator(mode="after")
    def passwords_match(self):
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self
