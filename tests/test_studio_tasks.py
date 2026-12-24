from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from decimal import Decimal
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.auth import create_access_token, hash_password
from app.database import Base, get_db
from app.main import app
from app.models import (
    StudioCriterionEvaluation,
    StudioEvaluation,
    StudioImprovementTask,
    StudioImprovementTaskEvent,
    StudioProject,
    StudioProjectMember,
    StudioProjectVersion,
    StudioRubricCriterion,
    User,
    UserRole,
)
from app.rate_limiting import get_rate_limit_store
from app.studio_ai import ensure_default_studio_rubric


@pytest.fixture
def task_api(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'studio-tasks.sqlite'}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    missing = object()
    old_db = app.dependency_overrides.get(get_db, missing)
    old_rate = app.dependency_overrides.get(get_rate_limit_store, missing)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_rate_limit_store] = lambda: None
    client = TestClient(app)
    try:
        now = datetime.now(timezone.utc)
        with TestSession() as db:
            owner = User(
                full_name="Task Owner", email="task-owner@example.test",
                password_hash=hash_password("test-password"), role=UserRole.STUDENT,
            )
            editor = User(
                full_name="Task Editor", email="task-editor@example.test",
                password_hash=hash_password("test-password"), role=UserRole.STUDENT,
            )
            viewer = User(
                full_name="Task Viewer", email="task-viewer@example.test",
                password_hash=hash_password("test-password"), role=UserRole.STUDENT,
            )
            outsider = User(
                full_name="Task Outsider", email="task-outsider@example.test",
                password_hash=hash_password("test-password"), role=UserRole.STUDENT,
            )
            db.add_all([owner, editor, viewer, outsider])
            db.flush()
            rubric = ensure_default_studio_rubric(db)
            project = StudioProject(
                owner_id=owner.id, title="Task Fixture Project", category="Education",
                academic_level="undergraduate_year_2", domain="Ecology", project_type="Prototype",
                problem_statement="Measure a local habitat change.",
                objectives=json.dumps([{"text": "Record observations", "success_criteria": ["Report sample"]}]),
                proposed_solution="A structured field notebook.", status="active",
            )
            db.add(project)
            db.flush()
            version = StudioProjectVersion(
                project_id=project.id, version_number=1, created_by_id=owner.id,
                title=project.title, category=project.category,
                problem_statement=project.problem_statement, objectives=project.objectives,
                proposed_solution=project.proposed_solution,
                academic_level=project.academic_level, domain=project.domain,
                project_type=project.project_type, is_finalized=True, finalized_at=now,
            )
            db.add(version)
            db.flush()
            evaluation = StudioEvaluation(
                project_id=project.id, project_version_id=version.id,
                rubric_version_id=rubric.id, evaluator_id=owner.id,
                status="succeeded", overall_feedback="Advisory evaluation.", weighted_score=2,
                created_at=now,
                completed_at=now,
            )
            db.add(evaluation)
            db.flush()
            criterion = db.query(type(rubric.criteria[0])).filter_by(rubric_version_id=rubric.id).order_by(
                type(rubric.criteria[0]).display_order
            ).first()
            result = StudioCriterionEvaluation(
                evaluation_id=evaluation.id, rubric_criterion_id=criterion.id,
                rating_status="scored", score=2, explanation="The validation sample is small.",
                strengths="[]", weaknesses=json.dumps(["Only one sample group was observed."]),
                recommendations=json.dumps(["Compare results across a second sample group."]),
                missing_evidence="[]",
            )
            db.add(result)
            db.flush()
            second_criterion = db.query(type(criterion)).filter(
                type(criterion).rubric_version_id == rubric.id,
                type(criterion).id != criterion.id,
            ).order_by(type(criterion).display_order).first()
            db.add(StudioCriterionEvaluation(
                evaluation_id=evaluation.id, rubric_criterion_id=second_criterion.id,
                rating_status="scored", score=2, explanation="Supporting evidence is incomplete.",
                strengths="[]", weaknesses=json.dumps(["The expected comparison is missing."]),
                recommendations="[]", missing_evidence="[]",
            ))
            from app.models import StudioRecommendation
            recommendation = StudioRecommendation(
                project_id=project.id, project_version_id=version.id,
                evaluation_id=evaluation.id, criterion_evaluation_id=result.id,
                criterion_key=criterion.key, recommendation_order=1,
                title="Compare sample groups", action="Compare a second sample group.",
                rationale="The evaluation found limited validation.",
                expected_outcome="Provide evidence for the next assessment.",
                priority="high", priority_score="0.6667",
                academic_level="undergraduate_year_2", context_basis="{}",
            )
            db.add(recommendation)
            db.add_all([
                StudioProjectMember(
                    project_id=project.id, user_id=editor.id, permission="editor",
                    status="active", invited_by_id=owner.id,
                ),
                StudioProjectMember(
                    project_id=project.id, user_id=viewer.id, permission="viewer",
                    status="active", invited_by_id=owner.id,
                ),
            ])
            db.commit()
            identities = {
                "owner": (owner.id, project.id, version.id, evaluation.id, recommendation.id),
                "editor": editor.id,
                "viewer": viewer.id,
                "outsider": outsider.id,
            }
        tokens = {
            name: {"Authorization": f"Bearer {create_access_token(user_id, UserRole.STUDENT)}"}
            for name, user_id in identities.items() if name != "owner"
        }
        tokens["owner"] = {"Authorization": f"Bearer {create_access_token(identities['owner'][0], UserRole.STUDENT)}"}
        yield client, TestSession, identities, tokens
    finally:
        if old_db is missing:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = old_db
        if old_rate is missing:
            app.dependency_overrides.pop(get_rate_limit_store, None)
        else:
            app.dependency_overrides[get_rate_limit_store] = old_rate
        engine.dispose()


def test_task_from_recommendation_manual_status_history_and_permissions(task_api):
    client, test_session, identities, headers = task_api
    _, project_id, version_id, evaluation_id, recommendation_id = identities["owner"]
    recommendation_url = f"/api/studio/projects/{project_id}/recommendations/{recommendation_id}/tasks"
    created = client.post(recommendation_url, headers=headers["owner"], json={})
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["project_id"] == project_id
    assert task["recommendation_id"] == recommendation_id
    assert task["evaluation_id"] == evaluation_id
    assert task["criterion_evaluation_id"] > 0
    assert task["status"] == "pending"
    assert task["completed_at"] is None
    assert task["history"][0]["event_type"] == "created"

    moved = client.patch(
        f"/api/studio/projects/{project_id}/tasks/{task['id']}",
        headers=headers["editor"],
        json={"status": "in_progress", "priority": "low"},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["status"] == "in_progress"
    assert moved.json()["priority"] == "low"
    assert moved.json()["completed_at"] is None
    assert len(moved.json()["history"]) == 3
    task_url = f"/api/studio/projects/{project_id}/tasks/{task['id']}"
    assert client.get(task_url, headers=headers["viewer"]).json()["status"] == "in_progress"

    completed = client.patch(
        f"/api/studio/projects/{project_id}/tasks/{task['id']}",
        headers=headers["owner"],
        json={"status": "completed", "description": "Compared both sample groups."},
    )
    assert completed.status_code == 200
    assert completed.json()["completed_at"] is not None
    assert len(completed.json()["history"]) == 5
    assert client.get(task_url, headers=headers["viewer"]).json()["status"] == "completed"

    manual = client.post(
        f"/api/studio/projects/{project_id}/tasks",
        headers=headers["editor"],
        json={"title": "Prepare report", "description": "Summarize the comparison.", "priority": "medium"},
    )
    assert manual.status_code == 201, manual.text
    assert manual.json()["recommendation_id"] is None
    assert manual.json()["status"] == "pending"

    assert client.get(task_url, headers=headers["viewer"]).status_code == 200
    assert client.get(f"/api/studio/projects/{project_id}/tasks", headers=headers["viewer"]).status_code == 200
    assert client.patch(task_url, headers=headers["viewer"], json={"status": "pending"}).status_code == 403
    assert client.get(task_url, headers=headers["outsider"]).status_code == 404
    assert client.post(recommendation_url, headers=headers["outsider"], json={}).status_code == 404
    with test_session() as db:
        assert db.query(StudioImprovementTask).filter_by(id=task["id"]).one().project_id == project_id
        assert db.query(StudioImprovementTaskEvent).filter_by(task_id=task["id"]).count() == 5
        assert db.get(StudioEvaluation, evaluation_id) is not None
        assert db.get(StudioProjectVersion, version_id).project_id == project_id


def test_recommendation_task_creation_is_idempotent_and_preserves_duplicates(task_api):
    client, session, identities, headers = task_api
    owner_id, project_id, _, _, recommendation_id = identities["owner"]
    url = f"/api/studio/projects/{project_id}/recommendations/{recommendation_id}/tasks"
    barrier = Barrier(4)

    def create(_):
        barrier.wait()
        response = client.post(url, headers=headers["owner"], json={})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(create, range(4)))
    assert len(set(ids)) == 1
    with session() as db:
        first = db.get(StudioImprovementTask, ids[0])
        duplicate = StudioImprovementTask(
            project_id=project_id, recommendation_id=recommendation_id,
            evaluation_id=first.evaluation_id, criterion_evaluation_id=first.criterion_evaluation_id,
            created_by_id=owner_id, title="Historical duplicate", description="Preserved history.",
            priority="medium", status="pending",
        )
        db.add(duplicate)
        db.commit()
        duplicate_id = duplicate.id
    assert client.post(url, headers=headers["owner"], json={}).json()["id"] == ids[0]
    manual = client.post(f"/api/studio/projects/{project_id}/tasks", headers=headers["owner"], json={
        "title": "Independent task", "description": "A separate manual task.",
    })
    assert manual.status_code == 201
    progress = client.get(f"/api/studio/projects/{project_id}/progress", headers=headers["owner"]).json()
    assert progress["tasks_total"] == 2
    assert progress["tasks_pending"] == 2
    with session() as db:
        assert db.get(StudioImprovementTask, duplicate_id) is not None
        assert db.query(StudioImprovementTaskEvent).filter_by(task_id=ids[0]).count() == 1


def test_duplicate_task_views_use_conservative_status_and_keep_history(task_api):
    client, session, identities, headers = task_api
    owner_id, project_id, _, _, recommendation_id = identities["owner"]
    base = f"/api/studio/projects/{project_id}"
    auth = headers["owner"]
    create_url = f"{base}/recommendations/{recommendation_id}/tasks"
    first = client.post(create_url, headers=auth, json={}).json()
    canonical_url = f"{base}/tasks/{first['id']}"
    assert client.patch(canonical_url, headers=auth, json={"status": "completed"}).status_code == 200
    with session() as db:
        original = db.get(StudioImprovementTask, first["id"])
        duplicate = StudioImprovementTask(
            project_id=project_id, recommendation_id=recommendation_id,
            evaluation_id=original.evaluation_id, criterion_evaluation_id=original.criterion_evaluation_id,
            created_by_id=owner_id, title="Earlier copy", description="Preserve this record.",
            priority="medium", status="pending",
        )
        db.add(duplicate)
        db.flush()
        duplicate_id = duplicate.id
        db.add(StudioImprovementTaskEvent(task_id=duplicate_id, actor_id=owner_id,
                                           event_type="created", new_value="pending"))
        db.commit()
    manual = client.post(f"{base}/tasks", headers=auth, json={
        "title": "Independent task", "description": "Keep this separate."
    }).json()
    listed = client.get(f"{base}/tasks", headers=auth).json()
    assert {row["id"] for row in listed} == {first["id"], manual["id"]}
    grouped = next(row for row in listed if row["id"] == first["id"])
    assert grouped["status"] == "pending"
    assert grouped["completed_at"] is None
    assert grouped["status_conflict"] and grouped["linked_record_count"] == 2
    assert {event["source_task_id"] for event in grouped["history"]} == {first["id"], duplicate_id}
    assert client.post(create_url, headers=auth, json={}).json()["id"] == first["id"]
    progress = client.get(f"{base}/progress", headers=auth).json()
    assert (progress["tasks_total"], progress["tasks_pending"], progress["tasks_completed"]) == (2, 2, 0)
    assert progress["recommendations_addressed"] == 0
    assert client.patch(f"{base}/tasks/{duplicate_id}", headers=auth, json={"status": "completed"}).status_code == 409
    updated = client.patch(canonical_url, headers=auth, json={"status": "completed"}).json()
    assert updated["status"] == "completed" and not updated["status_conflict"]
    assert client.get(canonical_url, headers=auth).json()["status"] == "completed"
    assert client.get(f"{base}/tasks/{duplicate_id}", headers=auth).json()["status"] == "completed"
    progress = client.get(f"{base}/progress", headers=auth).json()
    assert (progress["tasks_total"], progress["tasks_completed"], progress["recommendations_addressed"]) == (2, 1, 1)
    with session() as db:
        assert db.get(StudioImprovementTask, duplicate_id) is not None
        assert db.query(StudioImprovementTaskEvent).filter_by(task_id=duplicate_id).count() == 2


def test_task_rejects_cross_project_references_and_archive_mutations(task_api):
    client, test_session, identities, headers = task_api
    _, project_id, _, _, recommendation_id = identities["owner"]
    with test_session() as db:
        owner_id = identities["owner"][0]
        second = StudioProject(
            owner_id=owner_id, title="Other Project", category="Education",
            academic_level="undergraduate_year_2", domain="Ecology", project_type="Prototype",
            problem_statement="Another problem statement.", objectives="[]",
            proposed_solution="Another solution.", status="active",
        )
        db.add(second)
        db.commit()
        other_project_id = second.id
    invalid = client.post(
        f"/api/studio/projects/{other_project_id}/tasks",
        headers=headers["owner"],
        json={"title": "Invalid reference", "description": "Cross-project recommendation.", "recommendation_id": recommendation_id},
    )
    assert invalid.status_code == 422
    wrong_eval = client.post(
        f"/api/studio/projects/{other_project_id}/tasks",
        headers=headers["owner"],
        json={"title": "Invalid evaluation", "description": "References an evaluation from another project.", "evaluation_id": identities["owner"][3]},
    )
    assert wrong_eval.status_code == 422

    created = client.post(
        f"/api/studio/projects/{project_id}/recommendations/{recommendation_id}/tasks",
        headers=headers["owner"], json={},
    )
    assert created.status_code == 201
    archived = client.post(f"/api/studio/projects/{project_id}/archive", headers=headers["owner"])
    assert archived.status_code == 200
    task_url = f"/api/studio/projects/{project_id}/tasks/{created.json()['id']}"
    assert client.get(task_url, headers=headers["owner"]).status_code == 200
    assert client.patch(task_url, headers=headers["owner"], json={"status": "completed"}).status_code == 409
    assert client.post(
        f"/api/studio/projects/{project_id}/tasks", headers=headers["owner"],
        json={"title": "Blocked task", "description": "Archived project."},
    ).status_code == 409
    assert other_project_id != project_id


def test_project_progress_tracks_evaluations_tasks_recommendations_and_access(task_api):
    client, test_session, identities, headers = task_api
    owner_id, project_id, version_id, evaluation_id, recommendation_id = identities["owner"]
    rec_task = client.post(
        f"/api/studio/projects/{project_id}/recommendations/{recommendation_id}/tasks",
        headers=headers["owner"], json={},
    ).json()
    manual_task = client.post(
        f"/api/studio/projects/{project_id}/tasks",
        headers=headers["editor"],
        json={"title": "Prepare a comparison", "description": "Compare the sample sets."},
    ).json()
    assert client.patch(
        f"/api/studio/projects/{project_id}/tasks/{rec_task['id']}",
        headers=headers["owner"], json={"status": "completed"},
    ).status_code == 200

    with test_session() as db:
        old_version = db.get(StudioProjectVersion, version_id)
        version = StudioProjectVersion(
            project_id=project_id, version_number=2, created_by_id=owner_id,
            title=old_version.title, category=old_version.category,
            problem_statement=old_version.problem_statement, objectives=old_version.objectives,
            proposed_solution=old_version.proposed_solution,
            academic_level=old_version.academic_level, domain=old_version.domain,
            project_type=old_version.project_type, is_finalized=True,
            finalized_at=datetime.now(timezone.utc),
        )
        db.add(version)
        db.flush()
        previous = db.get(StudioEvaluation, evaluation_id)
        new_eval = StudioEvaluation(
            project_id=project_id, project_version_id=version.id,
            rubric_version_id=previous.rubric_version_id, evaluator_id=owner_id,
            status="partial", weighted_score=Decimal("3.00"),
            overall_feedback="Later advisory evaluation.",
            created_at=datetime.now(timezone.utc), completed_at=datetime.now(timezone.utc),
        )
        db.add(new_eval)
        db.flush()
        criteria = db.query(StudioRubricCriterion).filter_by(
            rubric_version_id=previous.rubric_version_id
        ).order_by(StudioRubricCriterion.display_order).limit(2).all()
        db.add_all([
            StudioCriterionEvaluation(
                evaluation_id=new_eval.id, rubric_criterion_id=criteria[0].id,
                rating_status="scored", score=3, explanation="The project added a comparison.",
                strengths="[]", weaknesses="[]", recommendations="[]", missing_evidence="[]",
            ),
            StudioCriterionEvaluation(
                evaluation_id=new_eval.id, rubric_criterion_id=criteria[1].id,
                rating_status="scored", score=2, explanation="Comparison is still limited.",
                strengths="[]", weaknesses="[]", recommendations="[]", missing_evidence="[]",
            ),
        ])
        db.commit()
        new_evaluation_id = new_eval.id
        new_version_id = version.id

    progress_url = f"/api/studio/projects/{project_id}/progress"
    response = client.get(progress_url, headers=headers["owner"])
    assert response.status_code == 200, response.text
    progress = response.json()
    assert [row["evaluation_id"] for row in progress["evaluation_history"]] == [evaluation_id, new_evaluation_id]
    assert [row["version_number"] for row in progress["evaluation_history"]] == [1, 2]
    assert progress["latest_score"] == "3.00"
    assert progress["previous_score"] == "2.00"
    assert progress["score_change"] == "1.00"
    assert progress["score_comparison_available"] is True
    first_criterion = next(row for row in progress["criterion_progress"] if row["observations"][0]["score"] == "2.00" and row["latest_score"] == "3.00")
    assert first_criterion["trend"] == "improving"
    recurring = [row for row in progress["recurring_weak_criteria"] if row["weak_evaluation_count"] == 2]
    assert recurring
    assert progress["tasks_total"] == 2
    assert progress["tasks_pending"] == 1
    assert progress["tasks_completed"] == 1
    assert progress["task_status_change_count"] == 1
    assert progress["task_status_change_counts"]["completed"] == 1
    assert progress["recommendations_total"] == 1
    assert progress["recommendations_addressed"] == 1
    assert progress["recommendations_unresolved"] == 0
    assert progress["recommendations"][0]["addressed_by_completed_task"] is True

    assert client.get(progress_url, headers=headers["viewer"]).status_code == 200
    assert client.get(progress_url, headers=headers["outsider"]).status_code == 404
    assert client.post(f"/api/studio/projects/{project_id}/archive", headers=headers["owner"]).status_code == 200
    archived = client.get(progress_url, headers=headers["owner"])
    assert archived.status_code == 200
    assert archived.json()["evaluation_history"][-1]["project_version_id"] == new_version_id
    assert client.get(f"/api/studio/projects/{identities['owner'][1] + 999999}/progress", headers=headers["owner"]).status_code == 404
    assert manual_task["status"] == "pending"


def test_project_progress_with_no_evaluations_or_tasks_is_empty(task_api):
    client, test_session, identities, headers = task_api
    with test_session() as db:
        project = StudioProject(
            owner_id=identities["owner"][0], title="Empty Progress Project", category="Education",
            academic_level="high_school", problem_statement="A second project.",
            objectives="[]", proposed_solution="No work recorded yet.", status="active",
        )
        db.add(project)
        db.commit()
        project_id = project.id
    response = client.get(f"/api/studio/projects/{project_id}/progress", headers=headers["owner"])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["evaluation_history"] == []
    assert result["latest_score"] is None
    assert result["previous_score"] is None
    assert result["score_change"] is None
    assert result["tasks_total"] == 0
    assert result["recommendations_total"] == 0
    assert result["recurring_weak_criteria"] == []
    assert result["criteria_requiring_attention"] == []
