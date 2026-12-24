"""Read-only project progress projections over Studio history records."""

import json
from collections import defaultdict
from decimal import Decimal

from sqlalchemy.orm import Session
from app.studio_task_groups import group_studio_tasks

from app.models import (
    StudioCriterionEvaluation,
    StudioEvaluation,
    StudioImprovementTask,
    StudioImprovementTaskEvent,
    StudioProjectVersion,
    StudioRecommendation,
)


def _json_list(value: str | None) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in parsed if isinstance(item, str)] if isinstance(parsed, list) else []


def build_project_progress(db: Session, project_id: int) -> dict:
    evaluations = (
        db.query(StudioEvaluation)
        .filter(StudioEvaluation.project_id == project_id)
        .order_by(StudioEvaluation.created_at, StudioEvaluation.id)
        .all()
    )
    eligible = [row for row in evaluations if row.status in {"succeeded", "partial"}]
    scored = [row for row in eligible if row.weighted_score is not None]
    latest_scored = scored[-1] if scored else None
    previous_scored = scored[-2] if len(scored) > 1 else None
    comparable = bool(
        latest_scored and previous_scored
        and latest_scored.rubric_version_id == previous_scored.rubric_version_id
    )
    score_change = (
        Decimal(latest_scored.weighted_score) - Decimal(previous_scored.weighted_score)
        if comparable else None
    )

    criterion_observations = defaultdict(list)
    weak_occurrences = defaultdict(list)
    latest_evaluation = eligible[-1] if eligible else None
    attention = []
    for evaluation in eligible:
        version = evaluation.project_version
        for result in evaluation.criterion_results:
            criterion = result.rubric_criterion
            observation = {
                "evaluation_id": evaluation.id,
                "project_version_id": evaluation.project_version_id,
                "version_number": version.version_number,
                "rubric_version_id": evaluation.rubric_version_id,
                "rating_status": result.rating_status,
                "score": result.score,
            }
            criterion_observations[criterion.key].append((criterion.name, observation))
            if result.rating_status == "scored" and result.score is not None and Decimal(result.score) <= Decimal("2"):
                weak_occurrences[(criterion.key, evaluation.rubric_version_id)].append((evaluation.id, criterion.name))
            if evaluation.id == (latest_evaluation.id if latest_evaluation else None) and (
                result.rating_status == "not_assessable"
                or (result.score is not None and Decimal(result.score) < Decimal("4"))
            ):
                attention.append({
                    "criterion_key": criterion.key,
                    "criterion_name": criterion.name,
                    "latest_evaluation_id": evaluation.id,
                    "latest_project_version_id": evaluation.project_version_id,
                    "rating_status": result.rating_status,
                    "score": result.score,
                    "missing_evidence": _json_list(result.missing_evidence),
                })

    criterion_progress = []
    for key, pairs in criterion_observations.items():
        observations = [item for _, item in pairs]
        previous = observations[-2] if len(observations) > 1 else None
        latest = observations[-1]
        trend = "not_comparable"
        delta = None
        if (
            previous is not None
            and previous["rating_status"] == latest["rating_status"] == "scored"
            and previous["score"] is not None and latest["score"] is not None
            and previous["rubric_version_id"] == latest["rubric_version_id"]
        ):
            delta = Decimal(latest["score"]) - Decimal(previous["score"])
            trend = "improving" if delta > 0 else "declining" if delta < 0 else "unchanged"
        criterion_progress.append({
            "criterion_key": key,
            "criterion_name": pairs[-1][0],
            "trend": trend,
            "previous_score": previous["score"] if previous else None,
            "latest_score": latest["score"],
            "score_change": delta,
            "observations": observations,
        })
    criterion_progress.sort(key=lambda item: item["criterion_key"])

    tasks = (
        db.query(StudioImprovementTask)
        .filter(StudioImprovementTask.project_id == project_id)
        .order_by(StudioImprovementTask.created_at, StudioImprovementTask.id)
        .all()
    )
    # Older projects may contain duplicate tasks for one recommendation.
    # Count the earliest linked task once, while leaving every record and
    # its event history available through the task endpoints.
    groups = group_studio_tasks(tasks)
    unique_tasks = [group.canonical for group in groups]
    task_items = [{
        "task_id": task.id,
        "title": task.title,
        "priority": task.priority,
        "status": group.status,
        "recommendation_id": task.recommendation_id,
        "criterion_evaluation_id": task.criterion_evaluation_id,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "completed_at": group.completed_at,
    } for group in groups for task in [group.canonical]]
    completed = [item for item in task_items if item["status"] == "completed"]
    outstanding = [item for item in task_items if item["status"] != "completed"]
    task_ids = [task.id for task in unique_tasks]
    status_events = (
        db.query(StudioImprovementTaskEvent, StudioImprovementTask.title)
        .join(StudioImprovementTask, StudioImprovementTask.id == StudioImprovementTaskEvent.task_id)
        .filter(
            StudioImprovementTask.project_id == project_id,
            StudioImprovementTask.id.in_(task_ids),
            StudioImprovementTaskEvent.event_type == "status_changed",
        )
        .order_by(StudioImprovementTaskEvent.created_at.desc(), StudioImprovementTaskEvent.id.desc())
        .all()
    ) if task_ids else []
    transition_counts = {"pending": 0, "in_progress": 0, "completed": 0}
    for event, _title in status_events:
        if event.new_value in transition_counts:
            transition_counts[event.new_value] += 1
    recent_changes = [{
        "event_id": event.id,
        "task_id": event.task_id,
        "task_title": title,
        "actor_id": event.actor_id,
        "old_status": event.old_value,
        "new_status": event.new_value,
        "created_at": event.created_at,
    } for event, title in status_events[:20]]

    recommendations = (
        db.query(StudioRecommendation)
        .filter(StudioRecommendation.project_id == project_id)
        .order_by(StudioRecommendation.created_at, StudioRecommendation.id)
        .all()
    )
    completed_recommendations = {
        group.canonical.recommendation_id for group in groups
        if group.status == "completed" and group.canonical.recommendation_id is not None
    }
    recommendation_items = [{
        "recommendation_id": recommendation.id,
        "evaluation_id": recommendation.evaluation_id,
        "project_version_id": recommendation.project_version_id,
        "criterion_key": recommendation.criterion_key,
        "title": recommendation.title,
        "priority": recommendation.priority,
        "addressed_by_completed_task": recommendation.id in completed_recommendations,
    } for recommendation in recommendations]

    recurring = []
    for (key, rubric_version_id), occurrences in weak_occurrences.items():
        if len(occurrences) >= 2:
            name = occurrences[-1][1]
            recurring.append({
                "criterion_key": key,
                "criterion_name": name,
                "rubric_version_id": rubric_version_id,
                "weak_evaluation_count": len(occurrences),
                "evaluation_ids": [evaluation_id for evaluation_id, _ in occurrences],
            })

    return {
        "project_id": project_id,
        "evaluation_history": [{
            "evaluation_id": evaluation.id,
            "project_version_id": evaluation.project_version_id,
            "version_number": evaluation.project_version.version_number,
            "rubric_version_id": evaluation.rubric_version_id,
            "status": evaluation.status,
            "weighted_score": evaluation.weighted_score,
            "created_at": evaluation.created_at,
            "completed_at": evaluation.completed_at,
        } for evaluation in evaluations],
        "latest_score": latest_scored.weighted_score if latest_scored else None,
        "previous_score": previous_scored.weighted_score if previous_scored else None,
        "score_change": score_change,
        "score_comparison_available": comparable,
        "criterion_progress": criterion_progress,
        "tasks_total": len(unique_tasks),
        "tasks_pending": sum(group.status == "pending" for group in groups),
        "tasks_in_progress": sum(group.status == "in_progress" for group in groups),
        "tasks_completed": len(completed),
        "completed_tasks": completed,
        "outstanding_tasks": outstanding,
        "task_status_change_count": len(status_events),
        "task_status_change_counts": transition_counts,
        "recent_task_status_changes": recent_changes,
        "recommendations_total": len(recommendations),
        "recommendations_addressed": len(completed_recommendations),
        "recommendations_unresolved": sum(
            recommendation.id not in completed_recommendations for recommendation in recommendations
        ),
        "recommendations": recommendation_items,
        "recurring_weak_criteria": recurring,
        "criteria_requiring_attention": attention,
    }
