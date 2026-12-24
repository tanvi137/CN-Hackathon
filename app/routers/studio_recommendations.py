"""Project recommendations derived from persisted Studio evaluations."""

import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import StudioEvaluation, StudioRecommendation, User
from app.routers.studio_projects import _project_access, require_studio_student
from app.schemas import (
    StudioRecommendationBundleOut,
    StudioRecommendationEvidenceOut,
    StudioRecommendationOut,
)
from app.studio_recommendations import generate_recommendations


router = APIRouter(prefix="/api/studio", tags=["Project Studio Recommendations"])


def _recommendation_out(row: StudioRecommendation) -> StudioRecommendationOut:
    evidence = []
    for link in sorted(row.evidence_references, key=lambda item: item.id):
        source = link.evaluation_evidence
        block = source.block
        evidence.append(StudioRecommendationEvidenceOut(
            evaluation_evidence_id=source.id,
            document_id=source.document_id,
            extraction_id=source.extraction_id,
            block_id=source.block_id,
            original_filename=source.document.original_filename,
            page_number=block.page_number,
            section_reference=block.section_reference,
            source_start=block.source_start,
            source_end=block.source_end,
        ))
    try:
        context = json.loads(row.context_basis)
    except (TypeError, ValueError):
        context = {}
    return StudioRecommendationOut(
        id=row.id,
        project_id=row.project_id,
        project_version_id=row.project_version_id,
        evaluation_id=row.evaluation_id,
        criterion_evaluation_id=row.criterion_evaluation_id,
        criterion_key=row.criterion_key,
        recommendation_order=row.recommendation_order,
        title=row.title,
        action=row.action,
        rationale=row.rationale,
        expected_outcome=row.expected_outcome,
        priority=row.priority,
        priority_score=row.priority_score,
        academic_level=row.academic_level,
        context_basis=context if isinstance(context, dict) else {},
        created_at=row.created_at,
        evidence=evidence,
    )


def _bundle(db: Session, project_id: int, evaluation: StudioEvaluation) -> StudioRecommendationBundleOut:
    rows = (
        db.query(StudioRecommendation)
        .filter(StudioRecommendation.project_id == project_id, StudioRecommendation.evaluation_id == evaluation.id)
        .order_by(StudioRecommendation.priority_score.desc(), StudioRecommendation.id)
        .all()
    )
    return StudioRecommendationBundleOut(
        project_id=project_id,
        project_version_id=evaluation.project_version_id,
        evaluation_id=evaluation.id,
        recommendations=[_recommendation_out(row) for row in rows],
    )


def _eligible_evaluation(db: Session, project_id: int, evaluation_id: int | None) -> StudioEvaluation:
    query = db.query(StudioEvaluation).filter(
        StudioEvaluation.project_id == project_id,
        StudioEvaluation.status.in_(("succeeded", "partial")),
    )
    if evaluation_id is not None:
        query = query.filter(StudioEvaluation.id == evaluation_id)
        evaluation = query.first()
    else:
        evaluation = query.order_by(StudioEvaluation.created_at.desc(), StudioEvaluation.id.desc()).first()
    if evaluation is None:
        raise HTTPException(status_code=409, detail="No completed Studio evaluation is available for recommendations.")
    return evaluation


@router.post(
    "/projects/{project_id}/recommendations",
    response_model=StudioRecommendationBundleOut,
    status_code=status.HTTP_200_OK,
)
def create_project_recommendations(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission not in {"owner", "editor"}:
        raise HTTPException(status_code=403, detail="Project edit permission is required to generate recommendations.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot generate new recommendations.")
    evaluation = _eligible_evaluation(db, project_id, None)
    try:
        generate_recommendations(db, evaluation)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except IntegrityError:
        # Concurrent generation may win the unique evaluation/criterion/order key.
        db.rollback()
    db.refresh(evaluation)
    return _bundle(db, project_id, evaluation)


@router.get(
    "/projects/{project_id}/recommendations",
    response_model=StudioRecommendationBundleOut,
)
def get_project_recommendations(
    project_id: int,
    evaluation_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    evaluation = _eligible_evaluation(db, project_id, evaluation_id)
    return _bundle(db, project_id, evaluation)
