"""Read-only, paginated Project Studio oversight for platform administrators."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.auth import require_roles
from app.database import get_db
from app.models import (
    StudioEvaluation,
    StudioProjectDocument,
    StudioRecommendation,
    StudioImprovementTask,
    StudioProject,
    StudioProjectMember,
    StudioProjectVersion,
    User,
    UserRole,
)
from app.studio_task_groups import group_studio_tasks
from app.pagination import set_pagination_headers
from app.routers.studio_evaluations import _evaluation_response

router = APIRouter(prefix="/api/admin/studio", tags=["Admin Project Studio"])


@router.get("/summary")
def studio_summary(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    return {
        "active_students": db.query(func.count(User.id)).filter(
            User.role == UserRole.STUDENT, User.is_active.is_(True)
        ).scalar(),
        "total_students": db.query(func.count(User.id)).filter(User.role == UserRole.STUDENT).scalar(),
        "projects": db.query(func.count(StudioProject.id)).scalar(),
        "active_projects": db.query(func.count(StudioProject.id)).filter(
            StudioProject.status == "active"
        ).scalar(),
        "archived_projects": db.query(func.count(StudioProject.id)).filter(
            StudioProject.status == "archived"
        ).scalar(),
        "evaluations": db.query(func.count(StudioEvaluation.id)).scalar(),
        "flagged_evaluations": db.query(func.count(StudioEvaluation.id)).filter(
            StudioEvaluation.status.in_(("partial", "failed"))
        ).scalar(),
        "recommendations": db.query(func.count(StudioRecommendation.id)).scalar(),
        "open_tasks": sum(g.status != "completed" for g in group_studio_tasks(db.query(StudioImprovementTask).all())),
    }


@router.get("/students")
def list_studio_students(
    response: Response,
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    query = db.query(User).filter(User.role == UserRole.STUDENT)
    if q:
        term = f"%{q.strip()}%"
        query = query.filter(or_(User.full_name.ilike(term), User.email.ilike(term)))
    total = query.count()
    rows = query.order_by(User.full_name.asc(), User.id.asc()).offset(offset).limit(limit).all()
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [{
        "id": row.id,
        "full_name": row.full_name,
        "email": row.email,
        "is_active": row.is_active,
        "email_verified": row.email_verified_at is not None,
        "created_at": row.created_at,
        "project_count": db.query(func.count(StudioProject.id)).filter(
            StudioProject.owner_id == row.id
        ).scalar(),
    } for row in rows]


@router.get("/projects")
def list_studio_projects(
    response: Response,
    q: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None, pattern="^(active|archived)$"),
    academic_level: str | None = Query(default=None, max_length=32),
    domain: str | None = Query(default=None, max_length=120),
    project_type: str | None = Query(default=None, max_length=80),
    attention: bool = False,
    sort: Literal["updated", "title"] = "updated",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    query = db.query(StudioProject, User).join(User, User.id == StudioProject.owner_id)
    if q:
        term = f"%{q.strip()}%"
        query = query.filter(or_(StudioProject.title.ilike(term), User.full_name.ilike(term), StudioProject.domain.ilike(term)))
    if status:
        query = query.filter(StudioProject.status == status)
    if academic_level:
        query = query.filter(StudioProject.academic_level == academic_level)
    if domain:
        query = query.filter(StudioProject.domain == domain)
    if project_type:
        query = query.filter(StudioProject.project_type == project_type)
    if attention:
        query = query.filter(StudioProject.id.in_(db.query(StudioEvaluation.project_id).filter(
            StudioEvaluation.status.in_(("partial", "failed"))
        )))
    total = query.count()
    order = (StudioProject.title.asc(), StudioProject.id.asc()) if sort == "title" else (StudioProject.updated_at.desc(), StudioProject.id.desc())
    rows = query.order_by(*order).offset(offset).limit(limit).all()
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    result = []
    for project, owner in rows:
        latest = db.query(StudioProjectVersion).filter(
            StudioProjectVersion.project_id == project.id
        ).order_by(StudioProjectVersion.version_number.desc()).first()
        result.append({
            "id": project.id,
            "title": project.title,
            "domain": project.domain,
            "project_type": project.project_type,
            "academic_level": project.academic_level,
            "status": project.status,
            "owner": {"id": owner.id, "full_name": owner.full_name, "email": owner.email},
            "version_count": db.query(func.count(StudioProjectVersion.id)).filter(
                StudioProjectVersion.project_id == project.id
            ).scalar(),
            "latest_version_id": latest.id if latest else None,
            "latest_version_number": latest.version_number if latest else None,
            "updated_at": project.updated_at,
        })
    return result


@router.get("/projects/{project_id}")
def get_studio_project(
    project_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    project = db.get(StudioProject, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Studio project not found.")
    members = db.query(StudioProjectMember).filter_by(project_id=project_id, status="active").all()
    versions = db.query(StudioProjectVersion).filter_by(project_id=project_id).order_by(
        StudioProjectVersion.version_number.desc()
    ).all()
    tasks = group_studio_tasks(db.query(StudioImprovementTask).filter_by(project_id=project_id).all())
    return {
        "id": project.id, "title": project.title, "status": project.status,
        "members": [{"name": m.user.full_name, "permission": m.permission} for m in members],
        "versions": [{
            "number": v.version_number, "finalized": v.is_finalized,
            "documents": [{"name": d.original_filename, "scan_status": d.scan_status,
                           "extraction_status": max(d.extractions, key=lambda x: x.id).status if d.extractions else None}
                          for d in v.documents],
        } for v in versions],
        "recommendations": db.query(func.count(StudioRecommendation.id)).filter_by(project_id=project_id).scalar(),
        "tasks": {status: sum(t.status == status for t in tasks) for status in ("pending", "in_progress", "completed")},
    }


@router.get("/evaluations")
def list_studio_evaluations(
    response: Response,
    flagged_only: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    query = db.query(StudioEvaluation, StudioProject.title, User.full_name).join(
        StudioProject, StudioProject.id == StudioEvaluation.project_id
    ).join(User, User.id == StudioEvaluation.evaluator_id)
    if flagged_only:
        query = query.filter(StudioEvaluation.status.in_(("partial", "failed")))
    total = query.count()
    rows = query.order_by(StudioEvaluation.created_at.desc(), StudioEvaluation.id.desc()).offset(offset).limit(limit).all()
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [{
        "project_title": title,
        "evaluator_name": evaluator,
        "evaluation": _evaluation_response(evaluation).model_dump(mode="json"),
        "requires_review": evaluation.status in {"partial", "failed"},
        "version_number": evaluation.project_version.version_number,
    } for evaluation, title, evaluator in rows]


@router.get("/evaluations/{evaluation_id}")
def get_studio_evaluation(
    evaluation_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    evaluation = db.query(StudioEvaluation).filter(StudioEvaluation.id == evaluation_id).first()
    if evaluation is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Studio evaluation not found.")
    return {**_evaluation_response(evaluation).model_dump(mode="json"),
            "version_number": evaluation.project_version.version_number}
