"""Authenticated Project Studio improvement task management."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    StudioCriterionEvaluation,
    StudioEvaluation,
    StudioImprovementTask,
    StudioImprovementTaskEvent,
    StudioProject,
    StudioRecommendation,
    User,
)
from app.routers.studio_projects import _project_access, require_studio_student
from app.schemas import (
    StudioImprovementTaskCreate,
    StudioImprovementTaskFromRecommendation,
    StudioImprovementTaskOut,
    StudioImprovementTaskUpdate,
)
from app.studio_recommendations import CRITERION_ACTION_TITLES
from app.studio_task_groups import TaskGroup, group_studio_tasks, task_group


router = APIRouter(prefix="/api/studio", tags=["Project Studio Improvement Tasks"])


def _task_out(task: StudioImprovementTask, group: TaskGroup | None = None) -> StudioImprovementTaskOut:
    group = group or TaskGroup([task])
    task = group.canonical
    events = [(row, member.id) for member in group.tasks for row in member.history]
    return StudioImprovementTaskOut(
        id=task.id,
        project_id=task.project_id,
        recommendation_id=task.recommendation_id,
        evaluation_id=task.evaluation_id,
        criterion_evaluation_id=task.criterion_evaluation_id,
        created_by_id=task.created_by_id,
        title=task.title,
        description=task.description,
        priority=task.priority,
        status=group.status,
        created_at=task.created_at,
        updated_at=task.updated_at,
        completed_at=group.completed_at,
        linked_record_count=len(group.tasks),
        status_conflict=len({member.status for member in group.tasks}) > 1,
        history=[
            {
                "id": row.id,
                "source_task_id": member_id,
                "actor_id": row.actor_id,
                "event_type": row.event_type,
                "old_value": row.old_value,
                "new_value": row.new_value,
                "created_at": row.created_at,
            }
            for row, member_id in sorted(events, key=lambda item: (item[0].created_at, item[0].id))
        ],
    )


def _group_out(db, task):
    group = task_group(db, task)
    return _task_out(group.canonical, group)


def _writable_project(db: Session, project_id: int, user: User) -> StudioProject:
    project, permission = _project_access(db, project_id, user)
    if permission not in {"owner", "editor"}:
        raise HTTPException(status_code=403, detail="Project edit permission is required.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot be modified.")
    return project


def _resolve_task_references(
    db: Session,
    project_id: int,
    recommendation_id: int | None,
    evaluation_id: int | None,
    criterion_evaluation_id: int | None,
):
    recommendation = None
    if recommendation_id is not None:
        recommendation = db.query(StudioRecommendation).filter(
            StudioRecommendation.id == recommendation_id,
            StudioRecommendation.project_id == project_id,
        ).first()
        if recommendation is None:
            raise HTTPException(status_code=422, detail="Recommendation does not belong to this project.")
        if evaluation_id is not None and evaluation_id != recommendation.evaluation_id:
            raise HTTPException(status_code=422, detail="Evaluation does not match the recommendation.")
        if criterion_evaluation_id is not None and criterion_evaluation_id != recommendation.criterion_evaluation_id:
            raise HTTPException(status_code=422, detail="Criterion does not match the recommendation.")
        evaluation_id = recommendation.evaluation_id
        criterion_evaluation_id = recommendation.criterion_evaluation_id

    evaluation = None
    if criterion_evaluation_id is not None:
        criterion = db.get(StudioCriterionEvaluation, criterion_evaluation_id)
        if criterion is None:
            raise HTTPException(status_code=422, detail="Criterion evaluation was not found.")
        if evaluation_id is not None and criterion.evaluation_id != evaluation_id:
            raise HTTPException(status_code=422, detail="Criterion does not belong to the supplied evaluation.")
        evaluation_id = criterion.evaluation_id

    if evaluation_id is not None:
        evaluation = db.query(StudioEvaluation).filter(
            StudioEvaluation.id == evaluation_id,
            StudioEvaluation.project_id == project_id,
        ).first()
        if evaluation is None:
            raise HTTPException(status_code=422, detail="Evaluation does not belong to this project.")
        if evaluation.status not in {"succeeded", "partial"}:
            raise HTTPException(status_code=422, detail="Tasks can reference only completed evaluations.")
        if criterion_evaluation_id is not None and evaluation.id != db.get(
            StudioCriterionEvaluation, criterion_evaluation_id
        ).evaluation_id:
            raise HTTPException(status_code=422, detail="Criterion does not belong to this evaluation.")
    elif criterion_evaluation_id is not None:
        raise HTTPException(status_code=422, detail="Criterion references require an evaluation.")

    if recommendation is not None and (
        recommendation.evaluation_id != evaluation_id
        or recommendation.criterion_evaluation_id != criterion_evaluation_id
    ):
        raise HTTPException(status_code=422, detail="Recommendation references are inconsistent.")
    return recommendation, evaluation_id, criterion_evaluation_id


def _event(db: Session, task: StudioImprovementTask, actor_id: int, event_type: str, old, new):
    db.add(StudioImprovementTaskEvent(
        task_id=task.id,
        actor_id=actor_id,
        event_type=event_type,
        old_value=old,
        new_value=new,
        created_at=datetime.now(timezone.utc),
    ))


def _create_task(
    db: Session,
    project_id: int,
    actor: User,
    *,
    title: str,
    description: str,
    priority: str,
    status_value: str,
    recommendation_id: int | None = None,
    evaluation_id: int | None = None,
    criterion_evaluation_id: int | None = None,
):
    if recommendation_id is not None:
        # Serialize all task creation paths for this recommendation. SQLite
        # needs an explicit write reservation because it ignores FOR UPDATE.
        connection = db.connection()
        if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        db.query(StudioRecommendation.id).filter(
            StudioRecommendation.id == recommendation_id,
            StudioRecommendation.project_id == project_id,
        ).with_for_update().first()
    recommendation, evaluation_id, criterion_evaluation_id = _resolve_task_references(
        db, project_id, recommendation_id, evaluation_id, criterion_evaluation_id
    )
    if recommendation is not None:
        existing = db.query(StudioImprovementTask).filter(
            StudioImprovementTask.project_id == project_id,
            StudioImprovementTask.recommendation_id == recommendation.id,
        ).order_by(StudioImprovementTask.id).with_for_update().first()
        if existing is not None:
            # Preserve historical duplicates and consistently return the first.
            db.commit()
            return existing
    now = datetime.now(timezone.utc)
    task = StudioImprovementTask(
        project_id=project_id,
        recommendation_id=recommendation.id if recommendation else None,
        evaluation_id=evaluation_id,
        criterion_evaluation_id=criterion_evaluation_id,
        created_by_id=actor.id,
        title=title,
        description=description,
        priority=priority,
        status=status_value,
        created_at=now,
        updated_at=now,
        completed_at=now if status_value == "completed" else None,
    )
    db.add(task)
    db.flush()
    _event(db, task, actor.id, "created", None, status_value)
    db.commit()
    db.refresh(task)
    return task


@router.post(
    "/projects/{project_id}/tasks",
    response_model=StudioImprovementTaskOut,
    status_code=status.HTTP_201_CREATED,
)
def create_manual_task(
    project_id: int,
    payload: StudioImprovementTaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _writable_project(db, project_id, current_user)
    return _group_out(db, _create_task(
        db,
        project_id,
        current_user,
        title=payload.title,
        description=payload.description,
        priority=payload.priority,
        status_value=payload.status,
        recommendation_id=payload.recommendation_id,
        evaluation_id=payload.evaluation_id,
        criterion_evaluation_id=payload.criterion_evaluation_id,
    ))


@router.post(
    "/projects/{project_id}/recommendations/{recommendation_id}/tasks",
    response_model=StudioImprovementTaskOut,
    status_code=status.HTTP_201_CREATED,
)
def create_task_from_recommendation(
    project_id: int,
    recommendation_id: int,
    payload: StudioImprovementTaskFromRecommendation | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _writable_project(db, project_id, current_user)
    recommendation = db.query(StudioRecommendation).filter(
        StudioRecommendation.id == recommendation_id,
        StudioRecommendation.project_id == project_id,
    ).first()
    if recommendation is None:
        raise HTTPException(status_code=404, detail="Recommendation not found.")
    payload = payload or StudioImprovementTaskFromRecommendation()
    return _group_out(db, _create_task(
        db,
        project_id,
        current_user,
        title=payload.title or (
            (CRITERION_ACTION_TITLES.get(recommendation.criterion_key, recommendation.title)
             + (f" · {recommendation.recommendation_order}" if recommendation.recommendation_order > 1 else ""))[:180]
            if recommendation.title.lower() in {"provide the missing evidence", "strengthen the project evidence"}
            else recommendation.title
        ),
        description=payload.description or recommendation.action,
        priority=payload.priority or recommendation.priority,
        status_value="pending",
        recommendation_id=recommendation.id,
    ))


@router.get("/projects/{project_id}/tasks", response_model=list[StudioImprovementTaskOut])
def list_project_tasks(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    rows = db.query(StudioImprovementTask).filter(
        StudioImprovementTask.project_id == project_id
    ).order_by(StudioImprovementTask.created_at.desc(), StudioImprovementTask.id.desc()).all()
    groups = group_studio_tasks(rows)
    return [_task_out(group.canonical, group) for group in sorted(
        groups, key=lambda group: (group.canonical.created_at, group.canonical.id), reverse=True
    )]


@router.get("/projects/{project_id}/tasks/{task_id}", response_model=StudioImprovementTaskOut)
def get_project_task(
    project_id: int,
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    task = db.query(StudioImprovementTask).filter(
        StudioImprovementTask.id == task_id,
        StudioImprovementTask.project_id == project_id,
    ).first()
    if task is None:
        raise HTTPException(status_code=404, detail="Improvement task not found.")
    group = task_group(db, task)
    # Keep individual historical duplicate records readable by their original ID.
    return _task_out(task, group) if task.id == group.canonical.id else _task_out(task)


@router.patch("/projects/{project_id}/tasks/{task_id}", response_model=StudioImprovementTaskOut)
def update_project_task(
    project_id: int,
    task_id: int,
    payload: StudioImprovementTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _writable_project(db, project_id, current_user)
    task = db.query(StudioImprovementTask).filter(
        StudioImprovementTask.id == task_id,
        StudioImprovementTask.project_id == project_id,
    ).first()
    if task is None:
        raise HTTPException(status_code=404, detail="Improvement task not found.")
    group = task_group(db, task, lock=True)
    if task.id != group.canonical.id:
        raise HTTPException(status_code=409, detail=f"Update canonical task {group.canonical.id} instead.")
    task = group.canonical
    values = payload.model_dump(exclude_unset=True)
    if not values:
        raise HTTPException(status_code=422, detail="At least one task field must be provided.")
    if any(value is None for value in values.values()):
        raise HTTPException(status_code=422, detail="Task fields cannot be null.")
    now = datetime.now(timezone.utc)
    changed = False
    for field, value in values.items():
        if field == "status":
            # A deliberate status change resolves conflicting historical copies.
            # Keep each record and append its own event rather than rewriting history.
            for member in group.tasks:
                if member.status == value:
                    continue
                _event(db, member, current_user.id, "status_changed", member.status, value)
                member.status = value
                member.completed_at = now if value == "completed" else None
                member.updated_at = now
                changed = True
            continue
        old = getattr(task, field)
        if old == value:
            continue
        setattr(task, field, value)
        event_type = f"{field}_changed"
        _event(db, task, current_user.id, event_type, str(old), str(value))
        changed = True
    if changed:
        task.updated_at = now
        db.commit()
        db.refresh(task)
    return _group_out(db, task)
