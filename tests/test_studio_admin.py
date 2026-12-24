"""Authorization and pagination coverage for read-only Studio Admin oversight."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models import StudioProject, User, UserRole


@pytest.fixture
def admin_studio_api(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'admin_studio.sqlite'}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_db
    with Session() as db:
        admin = User(full_name="Studio Admin", email="studio-admin@test.local", password_hash="unused", role=UserRole.ADMIN)
        student = User(full_name="Studio Student", email="studio-student@test.local", password_hash="unused", role=UserRole.STUDENT)
        db.add_all([admin, student])
        db.flush()
        project = StudioProject(
            owner_id=student.id, title="Evidence Workspace", category="Education",
            academic_level="undergraduate_year_2", domain="Education", project_type="Research",
            problem_statement="A problem that needs evidence and a careful project response.",
            objectives='[{"text":"Test the approach","success_criteria":[]}]',
            proposed_solution="A documented and testable project solution.", status="active",
        )
        db.add(project)
        db.commit()
        project_id = project.id
        admin_token = create_access_token(admin.id, admin.role)
        student_token = create_access_token(student.id, student.role)

    try:
        yield TestClient(app), admin_token, student_token, project_id
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def test_admin_studio_overview_is_paginated_and_admin_only(admin_studio_api):
    client, admin_token, student_token, project_id = admin_studio_api
    response = client.get("/api/admin/studio/summary", headers={"Authorization": f"Bearer {admin_token}"})
    assert response.status_code == 200, response.text
    assert response.json()["projects"] == 1

    projects = client.get(
        "/api/admin/studio/projects?limit=1&offset=0",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert projects.status_code == 200, projects.text
    assert projects.headers["x-total-count"] == "1"
    assert projects.json()[0]["id"] == project_id
    assert projects.json()[0]["owner"]["email"] == "studio-student@test.local"

    denied = client.get("/api/admin/studio/projects", headers={"Authorization": f"Bearer {student_token}"})
    assert denied.status_code == 403


def test_admin_studio_requires_authentication(admin_studio_api):
    client, *_ = admin_studio_api
    assert client.get("/api/admin/studio/students").status_code == 401


def test_admin_project_inspection_and_filters_are_read_only(admin_studio_api):
    client, admin_token, student_token, project_id = admin_studio_api
    headers = {"Authorization": f"Bearer {admin_token}"}
    response = client.get(
        "/api/admin/studio/projects?status=active&academic_level=undergraduate_year_2&domain=Education&sort=title",
        headers=headers,
    )
    assert response.status_code == 200
    assert [p["id"] for p in response.json()] == [project_id]
    assert client.get("/api/admin/studio/projects?attention=true", headers=headers).json() == []
    detail = client.get(f"/api/admin/studio/projects/{project_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["versions"] == []
    assert detail.json()["tasks"] == {"pending": 0, "in_progress": 0, "completed": 0}
    assert client.get(f"/api/admin/studio/projects/{project_id}", headers={
        "Authorization": f"Bearer {student_token}"
    }).status_code == 403
    assert client.post(f"/api/admin/studio/projects/{project_id}", headers=headers).status_code == 405
