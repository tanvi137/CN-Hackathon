"""Canonical views of historical recommendation-linked tasks."""

from dataclasses import dataclass

from app.models import StudioImprovementTask


@dataclass
class TaskGroup:
    tasks: list[StudioImprovementTask]

    @property
    def canonical(self):
        return self.tasks[0]

    @property
    def status(self):
        # An outstanding copy must never be reported as completed.
        statuses = {task.status for task in self.tasks}
        return "pending" if "pending" in statuses else "in_progress" if "in_progress" in statuses else "completed"

    @property
    def completed_at(self):
        if self.status != "completed":
            return None
        return max((task.completed_at for task in self.tasks if task.completed_at), default=None)


def group_studio_tasks(tasks):
    """Use the lowest ID as the stable canonical record, preserving manual tasks."""
    groups = {}
    for task in sorted(tasks, key=lambda row: row.id):
        key = (task.project_id, task.recommendation_id) if task.recommendation_id is not None else (task.project_id, None, task.id)
        groups.setdefault(key, []).append(task)
    return [TaskGroup(rows) for rows in groups.values()]


def task_group(db, task, *, lock=False):
    if task.recommendation_id is None:
        return TaskGroup([task])
    query = db.query(StudioImprovementTask).filter(
        StudioImprovementTask.project_id == task.project_id,
        StudioImprovementTask.recommendation_id == task.recommendation_id,
    ).order_by(StudioImprovementTask.id)
    if lock:
        query = query.with_for_update().populate_existing()
    return TaskGroup(query.all())
