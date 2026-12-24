from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.auth import require_roles
from app.database import get_db
from app.models import (
    AssignmentStatus,
    CriterionScore,
    Evaluation,
    JudgeAssignment,
    RubricCriterion,
    SubmissionStatus,
    User,
    UserRole,
)
from app.pagination import set_pagination_headers
from app.schemas import (
    AdminEvaluationOut,
    EvaluationCreate,
    EvaluationOut,
    EvaluationScoreOut,
)

judge_router = APIRouter(prefix="/api/judge/assignments", tags=["Judge Evaluations"])
admin_router = APIRouter(prefix="/api/admin/evaluations", tags=["Admin Evaluations"])

EXPECTED_WEIGHTS = {
    "Innovation & Originality": Decimal("0.25"),
    "Technical Execution": Decimal("0.30"),
    "Impact & Utility": Decimal("0.25"),
    "Craft & Presentation": Decimal("0.20"),
}
SCORE_QUANTUM = Decimal("0.01")


def _rubric_criteria(db: Session) -> dict[str, RubricCriterion]:
    criteria = db.query(RubricCriterion).order_by(RubricCriterion.display_order).all()
    by_name = {criterion.name: criterion for criterion in criteria}
    total_weight = sum((Decimal(item.weight) for item in criteria), Decimal("0"))
    weights_match = all(
        name in by_name and Decimal(by_name[name].weight) == weight
        for name, weight in EXPECTED_WEIGHTS.items()
    )
    if (
        set(by_name) != set(EXPECTED_WEIGHTS)
        or not weights_match
        or total_weight != Decimal("1.00")
        or any(criterion.max_score != 10 for criterion in criteria)
    ):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The evaluation rubric configuration is invalid; expected four criteria weighted to 100%.",
        )
    return by_name


def _evaluation_scores(evaluation: Evaluation) -> list[EvaluationScoreOut]:
    return [
        EvaluationScoreOut(
            criterion_id=score.criterion_id,
            criterion_name=score.criterion.name,
            score=float(score.score),
            weight=float(score.criterion.weight),
        )
        for score in sorted(evaluation.scores, key=lambda item: item.criterion.display_order)
    ]


def _judge_evaluation_out(evaluation: Evaluation) -> EvaluationOut:
    return EvaluationOut(
        id=evaluation.id,
        assignment_id=evaluation.assignment_id,
        scores=_evaluation_scores(evaluation),
        weighted_score=float(Decimal(str(evaluation.total_weighted_score)).quantize(SCORE_QUANTUM)),
        overall_feedback=evaluation.overall_feedback or "",
        evaluated_at=evaluation.evaluated_at,
    )


def _admin_evaluation_out(evaluation: Evaluation) -> AdminEvaluationOut:
    return AdminEvaluationOut(
        id=evaluation.id,
        submission_id=evaluation.assignment.submission_id,
        judge_id=evaluation.assignment.judge_id,
        is_finalized=evaluation.is_finalized,
        scores=_evaluation_scores(evaluation),
        weighted_score=float(Decimal(str(evaluation.total_weighted_score)).quantize(SCORE_QUANTUM)),
        overall_feedback=evaluation.overall_feedback or "",
        evaluated_at=evaluation.evaluated_at,
    )


@judge_router.post("/{assignment_id}/evaluate", response_model=EvaluationOut, status_code=status.HTTP_201_CREATED)
def submit_evaluation(
    assignment_id: int,
    payload: EvaluationCreate,
    db: Session = Depends(get_db),
    current_judge: User = Depends(require_roles(UserRole.JUDGE)),
):
    assignment = (
        db.query(JudgeAssignment)
        .filter(
            JudgeAssignment.id == assignment_id,
            JudgeAssignment.judge_id == current_judge.id,
        )
        .options(
            joinedload(JudgeAssignment.evaluation)
            .selectinload(Evaluation.scores)
            .joinedload(CriterionScore.criterion)
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    if assignment.submission.status != SubmissionStatus.SEALED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only sealed submissions can be evaluated.",
        )
    if assignment.evaluation:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This assignment already has an evaluation; revisions are not supported.",
        )

    criteria_by_name = _rubric_criteria(db)
    submitted_names = [item.criterion_name for item in payload.scores]
    if (
        len(set(submitted_names)) != len(submitted_names)
        or set(submitted_names) != set(criteria_by_name)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide each of the four rubric criteria exactly once.",
        )

    score_by_name = {item.criterion_name: item.score for item in payload.scores}
    weighted_total = sum(
        (
            score_by_name[name] * Decimal(str(criteria_by_name[name].weight))
            for name in EXPECTED_WEIGHTS
        ),
        Decimal("0"),
    ).quantize(SCORE_QUANTUM, rounding=ROUND_HALF_UP)

    evaluation = Evaluation(
        assignment_id=assignment.id,
        overall_feedback=payload.overall_feedback,
        total_weighted_score=weighted_total,
        is_finalized=True,
    )
    db.add(evaluation)
    try:
        db.flush()
        for name in EXPECTED_WEIGHTS:
            db.add(
                CriterionScore(
                    evaluation_id=evaluation.id,
                    criterion_id=criteria_by_name[name].id,
                    score=score_by_name[name],
                )
            )
        assignment.status = AssignmentStatus.REVIEWED
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(Evaluation)
            .filter(Evaluation.assignment_id == assignment_id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This assignment already has an evaluation; revisions are not supported.",
            )
        raise

    db.refresh(evaluation)
    return _judge_evaluation_out(evaluation)


@judge_router.get("/{assignment_id}/evaluation", response_model=EvaluationOut)
def get_judge_evaluation(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_judge: User = Depends(require_roles(UserRole.JUDGE)),
):
    assignment = (
        db.query(JudgeAssignment)
        .filter(
            JudgeAssignment.id == assignment_id,
            JudgeAssignment.judge_id == current_judge.id,
        )
        .options(
            joinedload(JudgeAssignment.evaluation)
            .selectinload(Evaluation.scores)
            .joinedload(CriterionScore.criterion)
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    if not assignment.evaluation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No evaluation has been submitted for this assignment.",
        )
    return _judge_evaluation_out(assignment.evaluation)


@admin_router.get("", response_model=list[AdminEvaluationOut])
def list_evaluations(
    response: Response,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    base_query = db.query(Evaluation)
    total = base_query.count()
    evaluations = (
        base_query.options(
            joinedload(Evaluation.assignment),
            selectinload(Evaluation.scores).joinedload(CriterionScore.criterion),
        )
        .order_by(Evaluation.evaluated_at.desc(), Evaluation.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [_admin_evaluation_out(evaluation) for evaluation in evaluations]
