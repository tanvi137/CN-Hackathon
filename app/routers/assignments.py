from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.auth import require_roles
from app.database import get_db
from app.models import JudgeAssignment, Submission, SubmissionStatus, User, UserRole
from app.pagination import set_pagination_headers
from app.schemas import (
    AdminAssignmentOut,
    AdminJudgeOut,
    AssignmentCreate,
    AssignmentJudgeOut,
    JudgeAssignmentOut,
    SubmissionOut,
)

admin_router = APIRouter(prefix="/api/admin/assignments", tags=["Admin Assignments"])
judge_router = APIRouter(prefix="/api/judge/assignments", tags=["Judge Assignments"])
judge_directory_router = APIRouter(prefix="/api/admin/judges", tags=["Admin Judges"])
MAX_JUDGES_PER_SUBMISSION = 3


@judge_directory_router.get("", response_model=list[AdminJudgeOut])
def list_judges(
    response: Response,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    query = db.query(User).filter(User.role == UserRole.JUDGE)
    total = query.count()
    judges = (
        query.order_by(User.full_name.asc(), User.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [AdminJudgeOut(id=judge.id, full_name=judge.full_name, email=judge.email) for judge in judges]


def _submission_out(submission: Submission) -> SubmissionOut:
    return SubmissionOut(
        id=submission.id,
        team_id=submission.team_id,
        team_name=submission.team.name,
        track=submission.team.track,
        kamon_symbol=submission.team.kamon_symbol,
        title=submission.title,
        tagline=submission.tagline,
        description=submission.description,
        tech_stack=submission.tech_stack,
        repo_url=submission.repo_url,
        demo_url=submission.demo_url,
        document_url=submission.document_url,
        status=submission.status,
        seal_hash=submission.seal_hash,
        submitted_at=submission.submitted_at,
        updated_at=submission.updated_at,
    )


def _admin_assignment_out(assignment: JudgeAssignment) -> AdminAssignmentOut:
    return AdminAssignmentOut(
        id=assignment.id,
        judge=AssignmentJudgeOut(
            id=assignment.judge.id,
            full_name=assignment.judge.full_name,
            email=assignment.judge.email,
        ),
        submission=_submission_out(assignment.submission),
        status=assignment.status,
        assigned_at=assignment.assigned_at,
    )


def _judge_assignment_out(assignment: JudgeAssignment) -> JudgeAssignmentOut:
    return JudgeAssignmentOut(
        id=assignment.id,
        submission=_submission_out(assignment.submission),
        status=assignment.status,
        assigned_at=assignment.assigned_at,
    )


@admin_router.post("", response_model=AdminAssignmentOut, status_code=status.HTTP_201_CREATED)
def create_assignment(
    payload: AssignmentCreate,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    # Serialize assignment creation for this submission. The locking assignment
    # read below is a current read on MySQL, so it sees assignments committed by
    # a request that held this row lock immediately before us.
    submission = (
        db.query(Submission)
        .filter(Submission.id == payload.submission_id)
        .with_for_update()
        .first()
    )
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")
    if submission.status != SubmissionStatus.SEALED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only sealed submissions can be assigned to judges.",
        )

    judge = db.query(User).filter(User.id == payload.judge_id).first()
    if not judge:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Judge not found.")
    if judge.role != UserRole.JUDGE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The selected user does not have the judge role.",
        )

    current_assignments = (
        db.query(JudgeAssignment)
        .filter(JudgeAssignment.submission_id == submission.id)
        .with_for_update()
        .all()
    )
    if any(assignment.judge_id == judge.id for assignment in current_assignments):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This submission is already assigned to this judge.",
        )
    if len(current_assignments) >= MAX_JUDGES_PER_SUBMISSION:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This submission already has the maximum of {MAX_JUDGES_PER_SUBMISSION} judge assignments.",
        )

    assignment = JudgeAssignment(judge_id=judge.id, submission_id=submission.id)
    db.add(assignment)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = (
            db.query(JudgeAssignment)
            .filter(
                JudgeAssignment.judge_id == judge.id,
                JudgeAssignment.submission_id == submission.id,
            )
            .first()
        )
        if duplicate:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This submission is already assigned to this judge.",
            )
        raise

    db.refresh(assignment)
    return _admin_assignment_out(assignment)


@admin_router.get("", response_model=list[AdminAssignmentOut])
def list_assignments(
    response: Response,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    base_query = db.query(JudgeAssignment)
    total = base_query.count()
    assignments = (
        base_query.options(
            joinedload(JudgeAssignment.judge),
            joinedload(JudgeAssignment.submission).joinedload(Submission.team),
        )
        .order_by(JudgeAssignment.assigned_at.desc(), JudgeAssignment.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [_admin_assignment_out(assignment) for assignment in assignments]


@judge_router.get("", response_model=list[JudgeAssignmentOut])
def list_judge_assignments(
    response: Response,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_judge: User = Depends(require_roles(UserRole.JUDGE)),
):
    base_query = db.query(JudgeAssignment).filter(JudgeAssignment.judge_id == current_judge.id)
    total = base_query.count()
    assignments = (
        base_query.options(
            joinedload(JudgeAssignment.submission).joinedload(Submission.team)
        )
        .order_by(JudgeAssignment.assigned_at.desc(), JudgeAssignment.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [_judge_assignment_out(assignment) for assignment in assignments]


@judge_router.get("/{assignment_id}", response_model=JudgeAssignmentOut)
def get_judge_assignment(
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
        .options(joinedload(JudgeAssignment.submission).joinedload(Submission.team))
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    return _judge_assignment_out(assignment)
