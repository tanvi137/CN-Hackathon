import asyncio
import logging
import re
import secrets
import time
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest
from fakeredis import FakeRedis, FakeServer
from fastapi import Depends
from fastapi.testclient import TestClient
import jwt
from passlib.hash import bcrypt as legacy_bcrypt
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.auth import create_access_token, hash_password, verify_password
from app.config import settings
from app.config import Settings
from app.database import Base, get_db
from app import database as database_module
from app.main import app
from app import main as main_module
from app.models import (
    CriterionScore,
    Evaluation,
    JudgeAssignment,
    LeaderboardEntry,
    LeaderboardPublication,
    RubricCriterion,
    Submission,
    SubmissionStatus,
    Team,
    User,
    UserRole,
)
from app.routers import submissions as submissions_router
from app.malware import ScanResult, ScanState, get_scanner
from app.rate_limiting import get_rate_limit_store
from app import rate_limiting as rate_limiting_module
from app.rate_limiting import RedisRateLimitStore, enforce_rate_limit
from app.storage import LocalPrivateStorage
from fastapi import HTTPException
from starlette.requests import Request


class CleanTestScanner:
    def scan(self, source_path):
        return ScanResult(ScanState.CLEAN)


@pytest.fixture
def api(tmp_path, monkeypatch):
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    with TestSession() as db:
        db.add_all(
            [
                RubricCriterion(name="Innovation & Originality", max_score=10, weight=0.25, display_order=1),
                RubricCriterion(name="Technical Execution", max_score=10, weight=0.30, display_order=2),
                RubricCriterion(name="Impact & Utility", max_score=10, weight=0.25, display_order=3),
                RubricCriterion(name="Craft & Presentation", max_score=10, weight=0.20, display_order=4),
            ]
        )
        db.commit()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_scanner] = lambda: CleanTestScanner()
    app.dependency_overrides[get_rate_limit_store] = lambda: None
    monkeypatch.setattr(submissions_router, "UPLOAD_DIR", tmp_path)
    client = TestClient(app)
    yield client, TestSession
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_scanner, None)
    app.dependency_overrides.pop(get_rate_limit_store, None)
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def register_user(client, email, full_name="Test Participant", role=None):
    payload = {
        "full_name": full_name,
        "email": email,
        "password": "testing-password-123",
    }
    if role is not None:
        payload["role"] = role
    return client.post("/api/auth/register", json=payload)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_health_and_database_readiness(api):
    client, _ = api
    assert client.get("/health").json() == {"status": "ok", "chamber": "open"}
    assert client.get("/api/health").json() == {"status": "ok", "chamber": "open"}
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}


def test_openapi_and_docs_routes_load_without_duplicate_api_routes(api):
    client, _ = api
    openapi = client.get("/openapi.json")
    docs = client.get("/docs")
    assert openapi.status_code == docs.status_code == 200
    assert openapi.json()["openapi"]
    assert "Swagger UI" in docs.text

    route_keys = []
    for route in app.routes:
        if getattr(route, "path", None) and getattr(route, "methods", None):
            route_keys.extend((route.path, method) for method in route.methods)
    assert len(route_keys) == len(set(route_keys))


def test_production_launcher_requires_production_environment(monkeypatch):
    from app import production as production_module

    monkeypatch.setattr(
        production_module,
        "settings",
        Settings(_env_file=None, ENVIRONMENT="development"),
    )
    with pytest.raises(SystemExit, match="ENVIRONMENT=production"):
        production_module.main()


def test_lifespan_logs_and_disposes_isolated_database(monkeypatch, caplog, tmp_path):
    monkeypatch.setenv("SQLITE_AUTO_CREATE", "1")
    isolated_engine = create_engine(f"sqlite:///{tmp_path / 'lifespan.db'}")
    isolated_sessions = sessionmaker(autocommit=False, autoflush=False, bind=isolated_engine)
    real_dispose = isolated_engine.dispose
    disposed = []

    def dispose_and_record():
        disposed.append(True)
        real_dispose()

    monkeypatch.setattr(main_module, "engine", isolated_engine)
    monkeypatch.setattr(main_module, "SessionLocal", isolated_sessions)
    monkeypatch.setattr(isolated_engine, "dispose", dispose_and_record)

    async def exercise_lifespan():
        async with main_module.lifespan(app):
            pass

    with caplog.at_level(logging.INFO, logger="app.lifecycle"):
        asyncio.run(exercise_lifespan())
    assert disposed == [True]
    lifecycle_events = [getattr(record, "event", None) for record in caplog.records]
    assert "startup_completed" in lifecycle_events
    assert "shutdown_completed" in lifecycle_events
    with isolated_sessions() as db:
        assert db.query(RubricCriterion).count() == 4

    production_settings = Settings(
        _env_file=None,
        DATABASE_URL=f"sqlite:///{tmp_path / 'lifespan.db'}",
        SECRET_KEY=secrets.token_urlsafe(48),
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        ENVIRONMENT="production",
        CORS_ORIGINS="https://test.example",
        REDIS_URL="rediss://unused",
        UPLOAD_STORAGE_BACKEND="local",
        UPLOAD_STORAGE_PATH=str(tmp_path / "uploads"),
        MALWARE_SCANNER="clamav",
        CLAMAV_HOST="clamav",
    )
    with isolated_engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        connection.execute(text("INSERT INTO alembic_version(version_num) VALUES (:revision)"), {"revision": main_module.SCHEMA_REVISION})
    monkeypatch.setattr(main_module, "settings", production_settings)
    monkeypatch.setattr(main_module, "validate_rate_limit_backend", lambda: None)
    monkeypatch.setattr(main_module, "validate_scanner", lambda: None)
    monkeypatch.setenv("APP_PRODUCTION_LAUNCHER", "1")
    create_all_calls = []
    monkeypatch.setattr(Base.metadata, "create_all", lambda **_kwargs: create_all_calls.append(True))
    with caplog.at_level(logging.INFO, logger="app.lifecycle"):
        asyncio.run(exercise_lifespan())
    assert create_all_calls == []
    assert disposed == [True, True]


def test_readiness_database_failure_is_safe_and_logged(api, caplog):
    client, _ = api
    previous = app.dependency_overrides[get_db]

    def unavailable_database():
        raise OperationalError(
            "SELECT private_marker", {"password": "db-secret-marker"}, Exception("driver-secret-marker")
        )

    app.dependency_overrides[get_db] = unavailable_database
    try:
        with caplog.at_level(logging.ERROR, logger="app.errors"):
            response = client.get("/ready")
    finally:
        app.dependency_overrides[get_db] = previous

    assert response.status_code == 503
    assert response.json()["success"] is False
    assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "private_marker" not in response.text
    assert "db-secret-marker" not in caplog.text
    assert "driver-secret-marker" not in caplog.text


def test_standard_error_envelopes_for_validation_auth_forbidden_and_not_found(api):
    client, TestSession = api
    validation = client.post(
        "/api/auth/register",
        json={"full_name": "Bad", "email": "not-an-email", "password": "short"},
    )
    assert validation.status_code == 422
    assert validation.json()["success"] is False
    assert validation.json()["error"]["code"] == "VALIDATION_ERROR"
    assert validation.json()["error"]["details"]

    anonymous = client.get("/api/auth/me")
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"

    participant = register_user(client, "envelope-participant@example.com").json()
    forbidden = client.get(
        "/api/admin/assignments", headers=bearer(participant["access_token"])
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "FORBIDDEN"

    judge = create_role_user(TestSession, "envelope-judge@example.com", UserRole.JUDGE)
    missing = client.get(
        "/api/judge/assignments/987654", headers=bearer(judge["access_token"])
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


def test_integrity_error_returns_conflict_and_rolls_back(api):
    client, TestSession = api
    with TestSession() as db:
        db.add(
            User(
                full_name="Existing User",
                email="integrity-existing@example.com",
                password_hash="test-hash",
                role=UserRole.PARTICIPANT,
            )
        )
        db.commit()

    path = "/_test/integrity-conflict"

    def trigger_integrity_error(db: Session = Depends(get_db)):
        db.add_all(
            [
                User(
                    full_name="Must Roll Back",
                    email="integrity-rollback@example.com",
                    password_hash="test-hash",
                    role=UserRole.PARTICIPANT,
                ),
                User(
                    full_name="Duplicate User",
                    email="integrity-existing@example.com",
                    password_hash="test-hash",
                    role=UserRole.PARTICIPANT,
                ),
            ]
        )
        db.commit()

    app.add_api_route(path, trigger_integrity_error, methods=["POST"])
    try:
        response = client.post(path)
    finally:
       app.router.routes[:] = [
    route for route in app.router.routes
    if getattr(route, "path", None) != path
]

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATABASE_CONFLICT"
    assert "integrity-existing@example.com" not in response.text
    with TestSession() as db:
        assert db.query(User).filter_by(email="integrity-rollback@example.com").count() == 0


def test_unexpected_error_response_and_logging_do_not_expose_exception_text(api, caplog):
    client, _ = api
    path = "/_test/unexpected-error"

    def trigger_unexpected_error():
        raise RuntimeError("exception-secret-marker")

    app.add_api_route(path, trigger_unexpected_error, methods=["GET"])
    try:
        quiet_client = TestClient(app, raise_server_exceptions=False)
        with caplog.at_level(logging.ERROR, logger="app.errors"):
            response = quiet_client.get(path)
    finally:
       app.router.routes[:] = [
    route for route in app.router.routes
    if getattr(route, "path", None) != path
]
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "exception-secret-marker" not in response.text
    assert "exception-secret-marker" not in caplog.text


def test_authentication_failure_logs_context_without_credentials(api, caplog):
    client, _ = api
    email = "log-private@example.com"
    password = "login-private-password-marker"
    with caplog.at_level(logging.WARNING, logger="app.errors"):
        response = client.post("/api/auth/login", data={"username": email, "password": password})
    assert response.status_code == 401
    assert "authentication_failure" in caplog.text
    assert email not in caplog.text
    assert password not in caplog.text


def test_password_hashing_avoids_bcrypt_truncation_and_keeps_legacy_verification():
    long_password = "x" * 100
    new_hash = hash_password(long_password)
    assert new_hash.startswith("$bcrypt-sha256$")
    assert verify_password(long_password, new_hash)
    assert not verify_password(long_password[:-1] + "y", new_hash)

    legacy_hash = legacy_bcrypt.hash("legacy-password")
    assert verify_password("legacy-password", legacy_hash)


def create_team(client, token, name="Test Clan"):
    return client.post(
        "/api/teams",
        headers=bearer(token),
        json={"name": name, "track": "Open Innovation", "kamon_symbol": "mitsudomoe"},
    )


def create_role_user(TestSession, email, role):
    with TestSession() as db:
        user = User(
            full_name=f"Test {role.value.title()}",
            email=email,
            password_hash=hash_password("testing-password-123"),
            role=role,
        )
        db.add(user)
        db.commit()
        user_id = user.id
    return {"id": user_id, "access_token": create_access_token(user_id, role)}


def test_admin_judge_directory_requires_admin_role(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "judge-directory-admin@example.com", UserRole.ADMIN)
    participant = create_role_user(TestSession, "judge-directory-participant@example.com", UserRole.PARTICIPANT)
    judge = create_role_user(TestSession, "judge-directory-judge@example.com", UserRole.JUDGE)

    url = "/api/admin/judges"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=bearer(participant["access_token"])).status_code == 403
    assert client.get(url, headers=bearer(judge["access_token"])).status_code == 403
    assert client.get(url, headers=bearer(admin["access_token"])).status_code == 200


def test_admin_judge_directory_returns_empty_list(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "empty-judge-directory-admin@example.com", UserRole.ADMIN)

    response = client.get("/api/admin/judges", headers=bearer(admin["access_token"]))

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers["x-total-count"] == "0"


def test_admin_judge_directory_lists_all_judges_without_sensitive_fields(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "multiple-judge-directory-admin@example.com", UserRole.ADMIN)
    first = create_role_user(TestSession, "judge-directory-one@example.com", UserRole.JUDGE)
    second = create_role_user(TestSession, "judge-directory-two@example.com", UserRole.JUDGE)
    create_role_user(TestSession, "judge-directory-not-a-judge@example.com", UserRole.PARTICIPANT)

    response = client.get("/api/admin/judges", headers=bearer(admin["access_token"]))

    assert response.status_code == 200
    judges = response.json()
    assert {judge["id"] for judge in judges} == {first["id"], second["id"]}
    assert all(set(judge) == {"id", "full_name", "email"} for judge in judges)
    assert all("password_hash" not in judge for judge in judges)
    assert response.headers["x-total-count"] == "2"


def create_sealed_submission(client, participant, team_name="Assignment Clan"):
    headers = bearer(participant["access_token"])
    team_response = create_team(client, participant["access_token"], team_name)
    assert team_response.status_code == 201
    team = team_response.json()
    scroll = client.post(
        "/api/submissions",
        headers=headers,
        json={
            "team_id": team["id"],
            "title": "Assignment Scroll",
            "tagline": "A clear and testable project tagline",
            "description": "A sufficiently detailed project description for review.",
            "tech_stack": "FastAPI",
            "repo_url": "https://github.com/example/assignment-scroll",
        },
    )
    assert scroll.status_code == 201
    upload = client.post(
        f"/api/submissions/{scroll.json()['id']}/document",
        headers=headers,
        files={"file": ("pitch.md", b"Pitch document", "text/markdown")},
    )
    assert upload.status_code == 200
    sealed = client.post(f"/api/submissions/{scroll.json()['id']}/seal", headers=headers)
    assert sealed.status_code == 200
    return sealed.json()


RUBRIC_SCORES = [
    {"criterion_name": "Innovation & Originality", "score": "8.00"},
    {"criterion_name": "Technical Execution", "score": "9.00"},
    {"criterion_name": "Impact & Utility", "score": "7.00"},
    {"criterion_name": "Craft & Presentation", "score": "8.00"},
]


def create_judge_assignment(client, TestSession, email_prefix="evaluation"):
    admin = create_role_user(TestSession, f"{email_prefix}-admin@example.com", UserRole.ADMIN)
    judge = create_role_user(TestSession, f"{email_prefix}-judge@example.com", UserRole.JUDGE)
    participant = register_user(client, f"{email_prefix}-participant@example.com").json()
    submission = create_sealed_submission(client, participant, f"{email_prefix.title()} Clan")
    response = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json={"submission_id": submission["id"], "judge_id": judge["id"]},
    )
    assert response.status_code == 201
    return admin, judge, participant, submission, response.json()


LEADERBOARD_WEIGHTS = {
    "Innovation & Originality": Decimal("0.25"),
    "Technical Execution": Decimal("0.30"),
    "Impact & Utility": Decimal("0.25"),
    "Craft & Presentation": Decimal("0.20"),
}


def seed_leaderboard_submission(
    TestSession,
    label,
    track,
    scores=None,
    *,
    finalized=True,
    sealed=True,
    weighted_score=None,
    judge_count=3,
    evaluation_count=None,
    score_sets=None,
):
    with TestSession() as db:
        suffix = label.lower().replace(" ", "-")
        creator = User(
            full_name=f"Creator {label}",
            email=f"leaderboard-creator-{suffix}@example.com",
            password_hash="test-hash",
            role=UserRole.PARTICIPANT,
        )
        judges = [
            User(
                full_name=f"Judge {label} {index + 1}",
                email=f"leaderboard-judge-{suffix}-{index + 1}@example.com",
                password_hash="test-hash",
                role=UserRole.JUDGE,
            )
            for index in range(judge_count)
        ]
        db.add_all([creator, *judges])
        db.flush()
        team = Team(
            name=f"Team {label}",
            track=track,
            invite_code=f"LB{creator.id:06X}",
            created_by=creator.id,
        )
        db.add(team)
        db.flush()
        submission = Submission(
            team_id=team.id,
            title=f"Submission {label}",
            tagline="A leaderboard test submission",
            description="An isolated leaderboard fixture submission.",
            repo_url="https://github.com/example/leaderboard-test",
            status=SubmissionStatus.SEALED if sealed else SubmissionStatus.DRAFT,
        )
        db.add(submission)
        db.flush()
        submission_id = submission.id
        if scores is not None:
            criteria = {
                criterion.name: criterion
                for criterion in db.query(RubricCriterion).all()
            }
            evaluation_count = judge_count if evaluation_count is None else evaluation_count
            for index, judge in enumerate(judges):
                assignment = JudgeAssignment(judge_id=judge.id, submission_id=submission.id)
                db.add(assignment)
                db.flush()
                if index >= evaluation_count:
                    continue
                evaluation_scores = score_sets[index] if score_sets else scores
                individual_weighted_score = weighted_score
                if individual_weighted_score is None:
                    individual_weighted_score = sum(
                        (
                            Decimal(str(evaluation_scores[name])) * weight
                            for name, weight in LEADERBOARD_WEIGHTS.items()
                        ),
                        Decimal("0"),
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                evaluation = Evaluation(
                    assignment_id=assignment.id,
                    total_weighted_score=float(individual_weighted_score),
                    is_finalized=finalized,
                )
                db.add(evaluation)
                db.flush()
                db.add_all(
                    [
                        CriterionScore(
                            evaluation_id=evaluation.id,
                            criterion_id=criteria[name].id,
                            score=float(value),
                        )
                        for name, value in evaluation_scores.items()
                    ]
                )
        db.commit()
    return submission_id


def add_leaderboard_evaluation(TestSession, submission_id, label, scores, finalized=True):
    with TestSession() as db:
        judge = User(
            full_name=f"Additional Judge {label}",
            email=f"additional-judge-{label}@example.com",
            password_hash="test-hash",
            role=UserRole.JUDGE,
        )
        db.add(judge)
        db.flush()
        assignment = JudgeAssignment(judge_id=judge.id, submission_id=submission_id)
        db.add(assignment)
        db.flush()
        weighted_score = sum(
            (Decimal(str(scores[name])) * weight for name, weight in LEADERBOARD_WEIGHTS.items()),
            Decimal("0"),
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        evaluation = Evaluation(
            assignment_id=assignment.id,
            total_weighted_score=float(weighted_score),
            is_finalized=finalized,
        )
        db.add(evaluation)
        db.flush()
        criteria = {criterion.name: criterion for criterion in db.query(RubricCriterion).all()}
        db.add_all(
            [
                CriterionScore(
                    evaluation_id=evaluation.id,
                    criterion_id=criteria[name].id,
                    score=float(value),
                )
                for name, value in scores.items()
            ]
        )
        db.commit()


def test_health_endpoint_is_public(api):
    client, _ = api
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "chamber": "open"}


@pytest.mark.parametrize("requested_role", [None, "participant", "student", "judge", "admin"])
def test_registration_always_creates_student_and_valid_jwt(api, requested_role):
    client, TestSession = api
    email = f"{requested_role or 'default'}@example.com"
    response = register_user(client, email, role=requested_role)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"access_token", "token_type", "user"}
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == email
    assert body["user"]["role"] == "student"

    claims = jwt.decode(
        body["access_token"], settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
    )
    assert claims["sub"] == str(body["user"]["id"])
    assert claims["role"] == "student"

    with TestSession() as db:
        user = db.get(User, body["user"]["id"])
        assert user is not None
        assert user.role == UserRole.STUDENT
        assert user.password_hash != "testing-password-123"


def test_login_current_user_and_invalid_credentials(api):
    client, _ = api
    registered = register_user(client, "login@example.com")
    assert registered.status_code == 201

    login = client.post(
        "/api/auth/login",
        data={"username": "LOGIN@example.com", "password": "testing-password-123"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == registered.json()["user"]["id"]
    assert login.json()["access_token"]

    current_user = client.get("/api/auth/me", headers=bearer(login.json()["access_token"]))
    assert current_user.status_code == 200
    assert current_user.json() == registered.json()["user"]


def test_disabled_judge_cannot_login_or_use_existing_jwt_and_admin_remains_active(api):
    client, TestSession = api
    with TestSession() as db:
        judge = User(
            full_name="Disabled Historical Judge",
            email="disabled-judge@example.com",
            password_hash=hash_password("testing-password-123"),
            role=UserRole.JUDGE,
            is_active=False,
        )
        active_legacy_judge = User(
            full_name="Legacy Judge Provisioning Fixture",
            email="active-legacy-judge@example.com",
            password_hash=hash_password("testing-password-123"),
            role=UserRole.JUDGE,
            is_active=True,
        )
        admin = User(
            full_name="Active Admin",
            email="active-admin@example.com",
            password_hash=hash_password("testing-password-123"),
            role=UserRole.ADMIN,
        )
        db.add_all([judge, active_legacy_judge, admin])
        db.commit()
        judge_id, admin_id = judge.id, admin.id

    denied_login = client.post(
        "/api/auth/login",
        data={"username": "disabled-judge@example.com", "password": "testing-password-123"},
    )
    assert denied_login.status_code == 401
    assert client.post(
        "/api/auth/login",
        data={"username": "active-legacy-judge@example.com", "password": "testing-password-123"},
    ).status_code == 401
    old_judge_token = create_access_token(judge_id, UserRole.JUDGE)
    assert client.get("/api/judge/assignments", headers=bearer(old_judge_token)).status_code == 401
    assert client.get("/api/judge/assignments/1", headers=bearer(old_judge_token)).status_code == 401

    admin_token = create_access_token(admin_id, UserRole.ADMIN)
    assert client.get("/api/admin/evaluations", headers=bearer(admin_token)).status_code == 200

    for username, password in (
        ("login@example.com", "wrong-password"),
        ("unregistered@example.com", "testing-password-123"),
    ):
        bad_login = client.post(
            "/api/auth/login",
            data={"username": username, "password": password},
        )
        assert bad_login.status_code == 401
        assert bad_login.json()["detail"] == "Incorrect email or password."
        assert username not in bad_login.text


def test_registration_validation_duplicate_and_me_authentication(api):
    client, _ = api
    payload = {
        "full_name": "Test Participant",
        "email": "duplicate@example.com",
        "password": "testing-password-123",
    }
    assert client.post("/api/auth/register", json=payload).status_code == 201
    duplicate = client.post("/api/auth/register", json=payload)
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"] == "Unable to create an account with these details."
    assert "duplicate@example.com" not in duplicate.text

    invalid = client.post(
        "/api/auth/register",
        json={"full_name": "A", "email": "not-an-email", "password": "short"},
    )
    assert invalid.status_code == 422


@pytest.mark.parametrize("password", ["x", "lowercaseonly", "123456", "!@#$", " "])
def test_registration_accepts_user_chosen_passwords(api, password):
    client, TestSession = api
    response = client.post(
        "/api/auth/register",
        json={"full_name": "Policy Test", "email": "policy@example.com", "password": password},
    )
    assert response.status_code == 201
    login = client.post(
        "/api/auth/login",
        data={"username": "policy@example.com", "password": password},
    )
    assert login.status_code == 200
    with TestSession() as db:
        user = db.query(User).filter(User.email == "policy@example.com").one()
        assert verify_password(password, user.password_hash)


def test_registration_rejects_empty_password(api):
    client, _ = api
    response = client.post(
        "/api/auth/register",
        json={"full_name": "Policy Test", "email": "empty-password@example.com", "password": ""},
    )
    assert response.status_code == 422

    assert client.get("/api/auth/me").status_code == 401
    invalid_token = client.get("/api/auth/me", headers=bearer("not-a-jwt"))
    assert invalid_token.status_code == 401


def test_team_create_join_list_and_relationship_persistence(api):
    client, TestSession = api
    owner = register_user(client, "owner@example.com").json()
    member = register_user(client, "member@example.com", full_name="Second Participant").json()

    created = create_team(client, owner["access_token"])
    assert created.status_code == 201
    team = created.json()
    assert re.fullmatch(r"[A-F0-9]{6}", team["invite_code"])
    assert team["created_by"] == owner["user"]["id"]
    assert len(team["members"]) == 1
    assert team["members"][0]["user_id"] == owner["user"]["id"]

    joined = client.post(
        "/api/teams/join",
        headers=bearer(member["access_token"]),
        json={"invite_code": team["invite_code"].lower(), "role_in_team": "Builder"},
    )
    assert joined.status_code == 200
    assert {row["user_id"] for row in joined.json()["members"]} == {
        owner["user"]["id"],
        member["user"]["id"],
    }

    mine = client.get("/api/teams/mine", headers=bearer(member["access_token"]))
    assert mine.status_code == 200
    assert [row["id"] for row in mine.json()] == [team["id"]]

    with TestSession() as db:
        stored_team = db.get(models.Team, team["id"])
        assert stored_team.created_by == owner["user"]["id"]
        assert {item.user_id for item in stored_team.members} == {
            owner["user"]["id"],
            member["user"]["id"],
        }


def test_team_authorization_and_invalid_or_duplicate_requests(api):
    client, _ = api
    owner = register_user(client, "team-owner@example.com").json()
    member = register_user(client, "team-member@example.com").json()

    assert client.post("/api/teams", json={"name": "No Token"}).status_code == 401
    created = create_team(client, owner["access_token"], name="Unique Clan")
    assert created.status_code == 201

    duplicate = create_team(client, owner["access_token"], name=" unique clan ")
    assert duplicate.status_code == 400

    missing = client.post(
        "/api/teams/join",
        headers=bearer(member["access_token"]),
        json={"invite_code": "NOPE"},
    )
    assert missing.status_code == 404

    team_code = created.json()["invite_code"]
    joined = client.post(
        "/api/teams/join",
        headers=bearer(member["access_token"]),
        json={"invite_code": team_code},
    )
    assert joined.status_code == 200
    repeated = client.post(
        "/api/teams/join",
        headers=bearer(member["access_token"]),
        json={"invite_code": team_code},
    )
    assert repeated.status_code == 400


def test_judges_and_admins_cannot_join_teams_or_mutate_team_submissions(api):
    client, TestSession = api
    participant = register_user(client, "role-boundary-owner@example.com").json()
    team = create_team(client, participant["access_token"], "Role Boundary Team").json()
    draft = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"],
            "title": "Role Boundary Draft",
            "tagline": "A project tagline long enough",
            "description": "A project description with enough detail.",
            "repo_url": "https://github.com/example/role-boundary",
        },
    )
    assert draft.status_code == 201
    judge = create_role_user(TestSession, "role-boundary-judge@example.com", UserRole.JUDGE)
    admin = create_role_user(TestSession, "role-boundary-admin@example.com", UserRole.ADMIN)

    for account in (judge, admin):
        headers = bearer(account["access_token"])
        assert client.post(
            "/api/teams/join",
            headers=headers,
            json={"invite_code": team["invite_code"]},
        ).status_code == 403
        assert client.post(
            "/api/teams", headers=headers, json={"name": "Blocked Role Team"}
        ).status_code == 403

    with TestSession() as db:
        db.add_all(
            [
                models.TeamMember(team_id=team["id"], user_id=judge["id"]),
                models.TeamMember(team_id=team["id"], user_id=admin["id"]),
            ]
        )
        db.commit()

    for account in (judge, admin):
        headers = bearer(account["access_token"])
        assert client.post(
            "/api/submissions",
            headers=headers,
            json={
                "team_id": team["id"],
                "title": "Unauthorized Update",
                "tagline": "A project tagline long enough",
                "description": "A project description with enough detail.",
                "repo_url": "https://github.com/example/role-boundary",
            },
        ).status_code == 403
        assert client.post(
            f"/api/submissions/{draft.json()['id']}/seal", headers=headers
        ).status_code == 403


def test_submission_upload_seal_and_persistence(api):
    client, TestSession = api
    participant = register_user(client, "submitter@example.com").json()
    team = create_team(client, participant["access_token"]).json()
    headers = bearer(participant["access_token"])
    payload = {
        "team_id": team["id"],
        "title": "A Mission Scroll",
        "tagline": "A useful hackathon project",
        "description": "A sufficiently detailed project description.",
        "tech_stack": "FastAPI, SQLite",
        "repo_url": "https://github.com/example/mission-scroll",
        "demo_url": "https://example.test/demo",
    }

    created = client.post("/api/submissions", headers=headers, json=payload)
    assert created.status_code == 201
    submission = created.json()
    assert submission["status"] == "draft"
    assert submission["team_name"] == team["name"]

    listed = client.get("/api/submissions", headers=headers)
    assert [item["id"] for item in listed.json()] == [submission["id"]]

    upload = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=headers,
        files={"file": ("brief.md", b"Mission brief", "text/markdown")},
    )
    assert upload.status_code == 200
    assert upload.json()["document_url"].startswith("/uploads/scroll_docs/scroll_")
    stored_name = Path(upload.json()["document_url"]).name
    stored_path = Path(submissions_router.UPLOAD_DIR) / stored_name
    assert stored_name != "brief.md"
    assert stored_path.is_file()
    assert stored_path.stat().st_mode & 0o777 == 0o600
    download = client.get(upload.json()["document_url"], headers=headers)
    assert download.status_code == 200
    assert download.content == b"Mission brief"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert client.get(upload.json()["document_url"]).status_code == 401
    assert client.get(
        "/uploads/scroll_docs/%2e%2e%2fmain.py", headers=headers
    ).status_code == 404
    unrelated = register_user(client, "unrelated-download@example.com").json()
    assert client.get(
        upload.json()["document_url"], headers=bearer(unrelated["access_token"])
    ).status_code == 404

    sealed = client.post(f"/api/submissions/{submission['id']}/seal", headers=headers)
    assert sealed.status_code == 200
    assert sealed.json()["status"] == "sealed"
    assert re.fullmatch(r"HANKO-[A-F0-9]{12}", sealed.json()["seal_hash"])
    assert sealed.json()["submitted_at"] is not None

    repeated_seal = client.post(f"/api/submissions/{submission['id']}/seal", headers=headers)
    assert repeated_seal.json()["seal_hash"] == sealed.json()["seal_hash"]
    # Public visibility of sealed submission metadata must not grant document access.
    assert client.get(
        upload.json()["document_url"], headers=bearer(unrelated["access_token"])
    ).status_code == 404

    admin = create_role_user(TestSession, "document-assignment-admin@example.com", UserRole.ADMIN)
    judge = create_role_user(TestSession, "document-assigned-judge@example.com", UserRole.JUDGE)
    unassigned_judge = create_role_user(
        TestSession, "document-unassigned-judge@example.com", UserRole.JUDGE
    )
    assigned = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json={"submission_id": submission["id"], "judge_id": judge["id"]},
    )
    assert assigned.status_code == 201
    assert client.get(
        upload.json()["document_url"], headers=bearer(judge["access_token"])
    ).status_code == 200
    assert client.get(
        upload.json()["document_url"], headers=bearer(unassigned_judge["access_token"])
    ).status_code == 404
    assert client.get(
        upload.json()["document_url"], headers=bearer(admin["access_token"])
    ).status_code == 200

    public_list = client.get("/api/submissions", headers=headers)
    assert [item["id"] for item in public_list.json()] == [submission["id"]]

    edited_after_seal = client.post("/api/submissions", headers=headers, json=payload)
    assert edited_after_seal.status_code == 400
    upload_after_seal = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=headers,
        files={"file": ("another.txt", b"late file", "text/plain")},
    )
    assert upload_after_seal.status_code == 400

    with TestSession() as db:
        stored = db.get(models.Submission, submission["id"])
        assert stored.status == SubmissionStatus.SEALED
        assert stored.seal_hash == sealed.json()["seal_hash"]
        assert stored.document_url == upload.json()["document_url"]
        assert stored.team.id == team["id"]


def test_submission_membership_visibility_and_judge_access(api):
    client, TestSession = api
    owner = register_user(client, "scroll-owner@example.com").json()
    outsider = register_user(client, "scroll-outsider@example.com").json()
    owner_team = create_team(client, owner["access_token"], "Owner Clan").json()
    outsider_team = create_team(client, outsider["access_token"], "Outsider Clan").json()

    def scroll(team_id, title):
        return {
            "team_id": team_id,
            "title": title,
            "tagline": "A project tagline long enough",
            "description": "A sufficiently detailed project description.",
            "repo_url": f"https://github.com/example/{title.lower().replace(' ', '-')}",
        }

    owner_scroll = client.post(
        "/api/submissions", headers=bearer(owner["access_token"]), json=scroll(owner_team["id"], "Owner Scroll")
    )
    outsider_scroll = client.post(
        "/api/submissions",
        headers=bearer(outsider["access_token"]),
        json=scroll(outsider_team["id"], "Outsider Scroll"),
    )
    assert owner_scroll.status_code == outsider_scroll.status_code == 201

    forbidden = client.post(
        "/api/submissions",
        headers=bearer(owner["access_token"]),
        json=scroll(outsider_team["id"], "Unauthorized Scroll"),
    )
    assert forbidden.status_code == 403
    forbidden_upload = client.post(
        f"/api/submissions/{outsider_scroll.json()['id']}/document",
        headers=bearer(owner["access_token"]),
        files={"file": ("brief.txt", b"not yours", "text/plain")},
    )
    assert forbidden_upload.status_code == 403
    outsider_upload = client.post(
        f"/api/submissions/{outsider_scroll.json()['id']}/document",
        headers=bearer(outsider["access_token"]),
        files={"file": ("private.txt", b"private draft", "text/plain")},
    )
    assert outsider_upload.status_code == 200
    hidden_document = client.get(
        outsider_upload.json()["document_url"], headers=bearer(owner["access_token"])
    )
    assert hidden_document.status_code == 404

    owner_view = client.get("/api/submissions", headers=bearer(owner["access_token"]))
    assert {item["id"] for item in owner_view.json()} == {owner_scroll.json()["id"]}
    owner_page = client.get(
        "/api/submissions?track=Open%20Innovation&limit=1&offset=0",
        headers=bearer(owner["access_token"]),
    )
    assert [item["id"] for item in owner_page.json()] == [owner_scroll.json()["id"]]
    assert owner_page.headers["x-total-count"] == "1"

    with TestSession() as db:
        judge = User(
            full_name="Isolated Test Judge",
            email="judge@example.com",
            password_hash=hash_password("testing-password-123"),
            role=UserRole.JUDGE,
        )
        db.add(judge)
        db.commit()
        judge_id = judge.id

    judge_token = create_access_token(judge_id, UserRole.JUDGE)
    assert client.get(
        outsider_upload.json()["document_url"], headers=bearer(judge_token)
    ).status_code == 404
    judge_view = client.get("/api/submissions", headers=bearer(judge_token))
    assert judge_view.json() == []
    sealed_only = client.get(
        "/api/submissions?sealed_only=true", headers=bearer(judge_token)
    )
    assert sealed_only.status_code == 200
    assert sealed_only.json() == []


def test_submission_invalid_inputs_and_unsupported_upload(api):
    client, _ = api
    participant = register_user(client, "invalid-submission@example.com").json()
    team = create_team(client, participant["access_token"]).json()
    headers = bearer(participant["access_token"])

    missing_team = client.post(
        "/api/submissions",
        headers=headers,
        json={
            "team_id": 987654,
            "title": "Valid Title",
            "tagline": "A sufficiently long tagline",
            "description": "A sufficiently long project description.",
            "repo_url": "https://github.com/example/repo",
        },
    )
    assert missing_team.status_code == 404

    invalid_payload = client.post(
        "/api/submissions",
        headers=headers,
        json={"team_id": team["id"], "title": "x", "tagline": "short", "description": "short", "repo_url": "not-a-url"},
    )
    assert invalid_payload.status_code == 422

    created = client.post(
        "/api/submissions",
        headers=headers,
        json={
            "team_id": team["id"],
            "title": "Valid Title",
            "tagline": "A sufficiently long tagline",
            "description": "A sufficiently long project description.",
            "repo_url": "https://github.com/example/repo",
        },
    )
    assert created.status_code == 201
    unsupported = client.post(
        f"/api/submissions/{created.json()['id']}/document",
        headers=headers,
        files={"file": ("payload.exe", b"not allowed", "application/octet-stream")},
    )
    assert unsupported.status_code == 400

    oversized = client.post(
        f"/api/submissions/{created.json()['id']}/document",
        headers=headers,
        files={"file": ("oversized.txt", b"x" * (15 * 1024 * 1024 + 1), "text/plain")},
    )
    assert oversized.status_code == 400
    assert oversized.json()["detail"] == "File exceeds the 15 MB limit."


def test_protected_team_and_submission_endpoints_reject_anonymous_requests(api):
    client, _ = api
    assert client.get("/api/teams/mine").status_code == 401
    assert client.post("/api/teams", json={"name": "Anonymous Clan"}).status_code == 401
    assert client.post("/api/teams/join", json={"invite_code": "ABCD"}).status_code == 401
    assert client.get("/api/submissions").status_code == 401
    assert client.post("/api/submissions").status_code == 401


def test_invalid_expired_and_malformed_jwts_are_rejected(api):
    client, _ = api
    for token in ("not-a-jwt", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.invalid"):
        assert client.get("/api/auth/me", headers=bearer(token)).status_code == 401
    expired = jwt.encode(
        {"sub": "1", "role": "participant", "exp": 1},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    assert client.get("/api/auth/me", headers=bearer(expired)).status_code == 401
    bad_claim = jwt.encode(
        {"sub": "1", "role": "root"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM
    )
    assert client.get("/api/auth/me", headers=bearer(bad_claim)).status_code == 401


def test_jwt_wrong_signature_algorithm_subject_role_and_extra_claims_are_rejected(api):
    client, _ = api
    claims = {"sub": "1", "role": "participant", "exp": 4_102_444_800}
    tokens = [
        jwt.encode(claims, "x" * 48, algorithm="HS256"),
        jwt.encode(claims, settings.SECRET_KEY, algorithm="HS384"),
        jwt.encode({"role": "participant", "exp": claims["exp"]}, settings.SECRET_KEY, algorithm="HS256"),
        jwt.encode({"sub": "1", "role": "root", "exp": claims["exp"]}, settings.SECRET_KEY, algorithm="HS256"),
        jwt.encode({**claims, "aud": "unexpected"}, settings.SECRET_KEY, algorithm="HS256"),
    ]
    for token in tokens:
        response = client.get("/api/auth/me", headers=bearer(token))
        assert response.status_code == 401
        assert "SECRET_KEY" not in response.text


def test_security_headers_and_no_sensitive_user_fields(api):
    client, _ = api
    response = register_user(client, "safe-response@example.com")
    assert response.status_code == 201
    assert "password_hash" not in response.text
    assert "testing-password-123" not in response.text
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_collection_pagination_headers_and_team_scope(api):
    client, _ = api
    owner = register_user(client, "paged-owner@example.com").json()
    outsider = register_user(client, "paged-outsider@example.com").json()
    for name in ("Page Team One", "Page Team Two", "Page Team Three"):
        assert create_team(client, owner["access_token"], name).status_code == 201
    create_team(client, outsider["access_token"], "Outsider Page Team")

    page_one = client.get(
        "/api/teams/mine?limit=2&offset=0", headers=bearer(owner["access_token"])
    )
    page_two = client.get(
        "/api/teams/mine?limit=2&offset=2", headers=bearer(owner["access_token"])
    )
    outsider_page = client.get(
        "/api/teams/mine?limit=2", headers=bearer(outsider["access_token"])
    )

    assert page_one.status_code == page_two.status_code == 200
    assert len(page_one.json()) == 2
    assert len(page_two.json()) == 1
    assert page_one.headers["x-total-count"] == "3"
    assert page_one.headers["x-page-limit"] == "2"
    assert page_two.headers["x-page-offset"] == "2"
    assert len(outsider_page.json()) == 1
    assert outsider_page.json()[0]["name"] == "Outsider Page Team"
    assert client.get(
        "/api/teams/mine?limit=101", headers=bearer(owner["access_token"])
    ).status_code == 422


def test_admin_assignment_page_uses_bounded_query_count(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "query-count-page-admin@example.com", UserRole.ADMIN)
    with TestSession() as db:
        for index in range(3):
            creator = User(
                full_name=f"Creator {index}",
                email=f"query-page-creator-{index}@example.com",
                password_hash="test-hash",
                role=UserRole.PARTICIPANT,
            )
            judge = User(
                full_name=f"Judge {index}",
                email=f"query-page-judge-{index}@example.com",
                password_hash="test-hash",
                role=UserRole.JUDGE,
            )
            db.add_all([creator, judge])
            db.flush()
            team = Team(
                name=f"Query Page Team {index}",
                track="Query Testing",
                invite_code=f"QRY{index:03d}",
                created_by=creator.id,
            )
            db.add(team)
            db.flush()
            submission = Submission(
                team_id=team.id,
                title=f"Query Page Submission {index}",
                tagline="A test project tagline",
                description="A test project description with enough detail.",
                repo_url="https://github.com/example/query-count",
                status=SubmissionStatus.SEALED,
            )
            db.add(submission)
            db.flush()
            db.add(JudgeAssignment(judge_id=judge.id, submission_id=submission.id))
        db.commit()

    statements = []
    engine = TestSession.kw["bind"]

    def count_selects(_conn, _cursor, statement, _params, _context, _executemany):
        if statement.lstrip().lower().startswith("select"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", count_selects)
    try:
        # Reproduce the prior list-plus-lazy-relationship serialization pattern.
        with TestSession() as db:
            old_style_rows = db.query(JudgeAssignment).all()
            for row in old_style_rows:
                _ = row.judge.email, row.submission.team.name
        legacy_select_count = len(statements)
        statements.clear()
        response = client.get(
            "/api/admin/assignments?limit=100", headers=bearer(admin["access_token"])
        )
    finally:
        event.remove(engine, "before_cursor_execute", count_selects)

    assert response.status_code == 200
    assert len(response.json()) == 3
    assert response.headers["x-total-count"] == "3"
    assert legacy_select_count == 10  # list plus three relationship loads per assignment
    assert len(statements) == 3  # auth lookup, count, joined assignment page


def test_production_settings_require_explicit_secret_and_origins(monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with pytest.raises(ValueError, match="SECRET_KEY must not be empty"):
         Settings(_env_file=None, SECRET_KEY="")
        with pytest.raises(ValueError):
         Settings(_env_file=None, ENVIRONMENT="production")
        with pytest.raises(ValueError, match="DATABASE_URL"):
         Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY=secrets.token_urlsafe(48),
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        CORS_ORIGINS="https://frontend.example",
        REDIS_URL="rediss://unused",
        UPLOAD_STORAGE_BACKEND="local",
        UPLOAD_STORAGE_PATH="/tmp/uploads",
        MALWARE_SCANNER="clamav",
        CLAMAV_HOST="clamav",
     )
        
        with pytest.raises(ValueError, match="CORS_ORIGINS"):
          Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DATABASE_URL="sqlite:///production-config-test.db",
            SECRET_KEY=secrets.token_urlsafe(48),
            ACCESS_TOKEN_EXPIRE_MINUTES=60,
            REDIS_URL="rediss://unused",
            UPLOAD_STORAGE_BACKEND="local",
            UPLOAD_STORAGE_PATH="/tmp/uploads",
            MALWARE_SCANNER="clamav",
            CLAMAV_HOST="clamav",
        )


def test_production_settings_require_shared_services_and_reject_weak_signing_config(tmp_path):
    common = {
        "_env_file": None,
        "ENVIRONMENT": "production",
        "DATABASE_URL": "mysql+pymysql://user:pass@localhost/hidden_scroll",
        "SECRET_KEY": secrets.token_urlsafe(48),
        "ACCESS_TOKEN_EXPIRE_MINUTES": 60,
        "CORS_ORIGINS": "https://frontend.example",
        "REDIS_URL": "rediss://redis.example/0",
        "UPLOAD_STORAGE_BACKEND": "local",
        "UPLOAD_STORAGE_PATH": str(tmp_path / "private-uploads"),
        "MALWARE_SCANNER": "clamav",
        "CLAMAV_HOST": "clamav.internal",
    }
    assert Settings(**common).ENVIRONMENT == "production"
    with pytest.raises(ValueError, match="must use TLS"):
        Settings(**{**common, "REDIS_URL": "redis://redis.example/0"})
    with pytest.raises(ValueError, match="REDIS_URL"):
        Settings(**{**common, "REDIS_URL": None})
    with pytest.raises(ValueError, match="too weak"):
        Settings(**{**common, "SECRET_KEY": "x" * 48})
    with pytest.raises(ValueError, match="Only HS256"):
        Settings(**{**common, "ALGORITHM": "HS384"})
    with pytest.raises(ValueError, match="S3_BUCKET"):
        Settings(**{**common, "UPLOAD_STORAGE_BACKEND": "s3", "S3_REGION": "us-east-1"})
    secret_marker = "UniqueSecretMarker_729!sample"
    with pytest.raises(ValueError) as error:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DATABASE_URL="mysql+pymysql://user:pass@localhost/hidden_scroll",
            SECRET_KEY=secret_marker,
            ACCESS_TOKEN_EXPIRE_MINUTES=60,
        )
    assert secret_marker not in str(error.value)
    with pytest.raises(ValueError, match="Wildcard CORS"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DATABASE_URL="sqlite:///production-config-test.db",
            SECRET_KEY=secrets.token_urlsafe(48),
            ACCESS_TOKEN_EXPIRE_MINUTES=60,
            CORS_ORIGINS="*",
            REDIS_URL="rediss://unused",
            UPLOAD_STORAGE_BACKEND="local",
            UPLOAD_STORAGE_PATH="/tmp/uploads",
            MALWARE_SCANNER="clamav",
            CLAMAV_HOST="clamav",
        )


def test_s3_endpoint_requires_https_in_production_and_allows_explicit_local_http(monkeypatch):
    production = {
        "_env_file": None,
        "ENVIRONMENT": "production",
        "DATABASE_URL": "mysql+pymysql://user:pass@localhost/hidden_scroll",
        "SECRET_KEY": secrets.token_urlsafe(48),
        "ACCESS_TOKEN_EXPIRE_MINUTES": 60,
        "CORS_ORIGINS": "https://frontend.example",
        "REDIS_URL": "rediss://redis.example/0",
        "UPLOAD_STORAGE_BACKEND": "s3",
        "S3_BUCKET": "private-test-bucket",
        "S3_REGION": "us-east-1",
        "MALWARE_SCANNER": "clamav",
        "CLAMAV_HOST": "clamav.internal",
    }
    assert Settings(**{**production, "S3_ENDPOINT_URL": "https://s3.example"}).S3_ENDPOINT_URL == "https://s3.example"
    with pytest.raises(ValueError, match="must use HTTPS"):
        Settings(**{**production, "S3_ENDPOINT_URL": "http://minio:9000"})

    local = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        DATABASE_URL="sqlite:///:memory:",
        UPLOAD_STORAGE_BACKEND="s3",
        S3_BUCKET="private-test-bucket",
        S3_REGION="us-east-1",
        S3_ENDPOINT_URL="http://127.0.0.1:9000",
    )
    assert local.S3_ENDPOINT_URL == "http://127.0.0.1:9000"

    # The test runner may set ENVIRONMENT=test globally. Remove it here to
    # exercise rejection when the setting is only taking its default value.
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    with pytest.raises(ValueError, match="explicit development or test mode"):
        Settings(_env_file=None, S3_ENDPOINT_URL="http://127.0.0.1:9000")


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://s3.example",
        "not-a-url",
        "https:///missing-host",
        "https://s3.example:invalid",
        "https://user:secret-marker@s3.example",
        "https://s3.example/?secret-marker",
        "https://s3.example/#secret-marker",
    ],
)
def test_s3_endpoint_rejects_malformed_unsupported_or_credential_bearing_urls(endpoint):
    with pytest.raises(ValueError) as error:
        Settings(_env_file=None, ENVIRONMENT="test", S3_ENDPOINT_URL=endpoint)
    assert "secret-marker" not in str(error.value)


def test_s3_client_uses_configured_bounded_timeouts_and_retries(monkeypatch):
    import app.storage as storage_module

    monkeypatch.setattr(settings, "S3_CONNECT_TIMEOUT_SECONDS", 4.5)
    monkeypatch.setattr(settings, "S3_READ_TIMEOUT_SECONDS", 42.0)
    monkeypatch.setattr(settings, "S3_MAX_ATTEMPTS", 4)
    captured = {}

    def make_client(service, **kwargs):
        captured["service"] = service
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(storage_module.boto3, "client", make_client)
    storage_module.S3PrivateStorage("private-test-bucket", "us-east-1", "https://s3.example")

    assert captured["service"] == "s3"
    config = captured["config"]
    assert config.connect_timeout == 4.5
    assert config.read_timeout == 42.0
    assert config.retries == {"mode": "standard", "total_max_attempts": 4}


@pytest.mark.parametrize("setting,value", [("S3_CONNECT_TIMEOUT_SECONDS", 0), ("S3_READ_TIMEOUT_SECONDS", float("inf")), ("S3_MAX_ATTEMPTS", 6)])
def test_s3_timeout_and_retry_settings_are_bounded(setting, value):
    with pytest.raises(ValueError):
        Settings(_env_file=None, ENVIRONMENT="test", **{setting: value})


def test_nonproduction_settings_reject_production_database_and_implicit_mysql_mode(monkeypatch):
    with pytest.raises(ValueError, match="production hidden_scroll database"):
        Settings(
            _env_file=None,
            ENVIRONMENT="development",
            DATABASE_URL="mysql+pymysql://not-a-real-user:not-a-real-password@localhost/hidden_scroll",
        )
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    with pytest.raises(ValueError, match="Explicit ENVIRONMENT"):
        Settings(
            _env_file=None,
            DATABASE_URL="mysql+pymysql://test:test@localhost/hidden_scroll_dev",
        )


def test_production_lifespan_refuses_direct_unguarded_startup(monkeypatch, tmp_path):
    production_settings = Settings(
        _env_file=None,
        DATABASE_URL=f"sqlite:///{tmp_path / 'production-guard.sqlite'}",
        SECRET_KEY=secrets.token_urlsafe(48),
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        ENVIRONMENT="production",
        CORS_ORIGINS="https://test.example",
        REDIS_URL="rediss://unused",
        UPLOAD_STORAGE_BACKEND="local",
        UPLOAD_STORAGE_PATH=str(tmp_path / "uploads"),
        MALWARE_SCANNER="clamav",
        CLAMAV_HOST="clamav",
    )
    monkeypatch.setattr(main_module, "settings", production_settings)
    monkeypatch.delenv("APP_PRODUCTION_LAUNCHER", raising=False)

    async def exercise_lifespan():
        async with main_module.lifespan(app):
            pass

    with pytest.raises(RuntimeError, match="guarded app.production launcher"):
        asyncio.run(exercise_lifespan())


def test_admin_assigns_sealed_submission_and_judge_reads_only_owned_assignments(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "phase3-admin@example.com", UserRole.ADMIN)
    judge = create_role_user(TestSession, "phase3-judge@example.com", UserRole.JUDGE)
    other_judge = create_role_user(TestSession, "phase3-other-judge@example.com", UserRole.JUDGE)
    participant = register_user(client, "phase3-participant@example.com").json()
    submission = create_sealed_submission(client, participant)
    other_participant = register_user(client, "phase3-other-participant@example.com").json()
    other_submission = create_sealed_submission(
        client, other_participant, "Other Assignment Clan"
    )

    assigned = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json={"submission_id": submission["id"], "judge_id": judge["id"]},
    )
    assert assigned.status_code == 201
    assignment = assigned.json()
    assert assignment["id"] > 0
    assert assignment["judge"] == {
        "id": judge["id"],
        "full_name": "Test Judge",
        "email": "phase3-judge@example.com",
    }
    assert assignment["submission"]["id"] == submission["id"]
    assert assignment["submission"]["team_name"] == "Assignment Clan"
    assert assignment["submission"]["document_url"] == submission["document_url"]
    assert assignment["assigned_at"]
    assert assignment["status"] == "pending"

    other_assigned = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json={"submission_id": other_submission["id"], "judge_id": other_judge["id"]},
    )
    assert other_assigned.status_code == 201

    judge_list = client.get(
        "/api/judge/assignments", headers=bearer(judge["access_token"])
    )
    assert judge_list.status_code == 200
    assert [item["id"] for item in judge_list.json()] == [assignment["id"]]
    assert "judge" not in judge_list.json()[0]

    own_detail = client.get(
        f"/api/judge/assignments/{assignment['id']}",
        headers=bearer(judge["access_token"]),
    )
    assert own_detail.status_code == 200
    assert own_detail.json()["submission"]["description"] == submission["description"]
    assert own_detail.json()["submission"]["document_url"] == submission["document_url"]

    other_list = client.get(
        "/api/judge/assignments", headers=bearer(other_judge["access_token"])
    )
    assert other_list.status_code == 200
    assert [item["id"] for item in other_list.json()] == [other_assigned.json()["id"]]
    assert other_list.json()[0]["submission"]["id"] == other_submission["id"]
    other_detail = client.get(
        f"/api/judge/assignments/{assignment['id']}",
        headers=bearer(other_judge["access_token"]),
    )
    assert other_detail.status_code == 404
    assert other_detail.json()["detail"] == "Assignment not found."

    admin_list = client.get("/api/admin/assignments", headers=bearer(admin["access_token"]))
    assert admin_list.status_code == 200
    assert {item["id"] for item in admin_list.json()} == {
        assignment["id"],
        other_assigned.json()["id"],
    }

    with TestSession() as db:
        stored = db.get(models.JudgeAssignment, assignment["id"])
        assert stored.judge_id == judge["id"]
        assert stored.submission_id == submission["id"]
        assert stored.submission.status == SubmissionStatus.SEALED
        assert stored.submission.team.name == "Assignment Clan"


def test_assignment_rejects_unsealed_submission_participant_judge_and_duplicates(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "validation-admin@example.com", UserRole.ADMIN)
    judge = create_role_user(TestSession, "validation-judge@example.com", UserRole.JUDGE)
    participant = register_user(client, "validation-participant@example.com").json()
    team = create_team(client, participant["access_token"], "Unsealed Clan").json()
    draft = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"],
            "title": "Draft Scroll",
            "tagline": "A sufficiently long project tagline",
            "description": "A sufficiently detailed project description.",
            "repo_url": "https://github.com/example/draft-scroll",
        },
    )
    assert draft.status_code == 201

    unsealed = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json={"submission_id": draft.json()["id"], "judge_id": judge["id"]},
    )
    assert unsealed.status_code == 400
    assert unsealed.json()["detail"] == "Only sealed submissions can be assigned to judges."

    sealed = client.post(
        f"/api/submissions/{draft.json()['id']}/seal",
        headers=bearer(participant["access_token"]),
    )
    assert sealed.status_code == 200
    assignment_payload = {"submission_id": sealed.json()["id"], "judge_id": judge["id"]}

    participant_attempt = client.post(
        "/api/admin/assignments",
        headers=bearer(participant["access_token"]),
        json=assignment_payload,
    )
    assert participant_attempt.status_code == 403
    judge_attempt = client.post(
        "/api/admin/assignments",
        headers=bearer(judge["access_token"]),
        json=assignment_payload,
    )
    assert judge_attempt.status_code == 403

    successful = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json=assignment_payload,
    )
    assert successful.status_code == 201
    duplicate = client.post(
        "/api/admin/assignments",
        headers=bearer(admin["access_token"]),
        json=assignment_payload,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "This submission is already assigned to this judge."


def test_sealed_submission_accepts_three_distinct_judges_and_rejects_duplicate_or_fourth(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "three-judge-limit-admin@example.com", UserRole.ADMIN)
    judges = [
        create_role_user(TestSession, f"three-judge-limit-{index}@example.com", UserRole.JUDGE)
        for index in range(1, 5)
    ]
    participant = register_user(client, "three-judge-limit-participant@example.com").json()
    submission = create_sealed_submission(client, participant, "Three Judge Clan")
    headers = bearer(admin["access_token"])

    assignments = []
    for judge in judges[:3]:
        response = client.post(
            "/api/admin/assignments",
            headers=headers,
            json={"submission_id": submission["id"], "judge_id": judge["id"]},
        )
        assert response.status_code == 201
        assignments.append(response.json())

    duplicate = client.post(
        "/api/admin/assignments",
        headers=headers,
        json={"submission_id": submission["id"], "judge_id": judges[0]["id"]},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "This submission is already assigned to this judge."

    fourth = client.post(
        "/api/admin/assignments",
        headers=headers,
        json={"submission_id": submission["id"], "judge_id": judges[3]["id"]},
    )
    assert fourth.status_code == 409
    assert fourth.json()["detail"] == "This submission already has the maximum of 3 judge assignments."
    assert len({assignment["judge"]["id"] for assignment in assignments}) == 3


def test_three_assigned_judges_submit_independent_evaluations_and_average(api):
    client, TestSession = api
    admin, first_judge, _, submission, first_assignment = create_judge_assignment(
        client, TestSession, "three-independent-reviews"
    )
    second_judge = create_role_user(TestSession, "three-independent-review-2@example.com", UserRole.JUDGE)
    third_judge = create_role_user(TestSession, "three-independent-review-3@example.com", UserRole.JUDGE)
    assignments = [first_assignment]
    for judge in (second_judge, third_judge):
        response = client.post(
            "/api/admin/assignments",
            headers=bearer(admin["access_token"]),
            json={"submission_id": submission["id"], "judge_id": judge["id"]},
        )
        assert response.status_code == 201
        assignments.append(response.json())

    score_sets = [
        RUBRIC_SCORES,
        [{"criterion_name": name, "score": "9.00"} for name in LEADERBOARD_WEIGHTS],
        [{"criterion_name": name, "score": "10.00"} for name in LEADERBOARD_WEIGHTS],
    ]
    for judge, assignment, scores in zip((first_judge, second_judge, third_judge), assignments, score_sets):
        response = client.post(
            f"/api/judge/assignments/{assignment['id']}/evaluate",
            headers=bearer(judge["access_token"]),
            json={"overall_feedback": f"Review from judge {judge['id']}", "scores": scores},
        )
        assert response.status_code == 201

    with TestSession() as db:
        stored_assignments = [db.get(JudgeAssignment, item["id"]) for item in assignments]
        assert [item.status for item in stored_assignments] == [models.AssignmentStatus.REVIEWED] * 3
        weighted_scores = [item.evaluation.total_weighted_score for item in stored_assignments]
        assert weighted_scores == [Decimal("8.05"), Decimal("9.00"), Decimal("10.00")]

    preview = client.get(
        "/api/admin/leaderboard/preview",
        headers=bearer(admin["access_token"]),
    )
    assert preview.status_code == 200
    assert len(preview.json()) == 1
    assert preview.json()[0]["submission_id"] == submission["id"]
    assert preview.json()[0]["weighted_score"] == 9.02


def test_assignment_admin_and_judge_endpoints_reject_anonymous_users(api):
    client, _ = api
    payload = {"submission_id": 1, "judge_id": 1}
    assert client.post("/api/admin/assignments", json=payload).status_code == 401
    assert client.get("/api/admin/assignments").status_code == 401
    assert client.get("/api/judge/assignments").status_code == 401
    assert client.get("/api/judge/assignments/1").status_code == 401


def test_assignment_invalid_ids_and_non_judge_target_are_rejected(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "invalid-admin@example.com", UserRole.ADMIN)
    participant = register_user(client, "invalid-target@example.com").json()
    sealed_submission = create_sealed_submission(
        client, register_user(client, "invalid-owner@example.com").json(), "Invalid ID Clan"
    )
    headers = bearer(admin["access_token"])

    missing_submission = client.post(
        "/api/admin/assignments",
        headers=headers,
        json={"submission_id": 999999, "judge_id": participant["user"]["id"]},
    )
    assert missing_submission.status_code == 404
    assert missing_submission.json()["detail"] == "Submission not found."

    missing_judge = client.post(
        "/api/admin/assignments",
        headers=headers,
        json={"submission_id": sealed_submission["id"], "judge_id": 999999},
    )
    assert missing_judge.status_code == 404
    assert missing_judge.json()["detail"] == "Judge not found."

    participant_as_judge = client.post(
        "/api/admin/assignments",
        headers=headers,
        json={"submission_id": sealed_submission["id"], "judge_id": participant["user"]["id"]},
    )
    assert participant_as_judge.status_code == 400
    assert participant_as_judge.json()["detail"] == "The selected user does not have the judge role."

    assert client.get(
        "/api/admin/assignments", headers=bearer(participant["access_token"])
    ).status_code == 403
    assert client.get(
        "/api/judge/assignments", headers=bearer(participant["access_token"])
    ).status_code == 403
    assert client.get(
        f"/api/judge/assignments/{sealed_submission['id']}",
        headers=bearer(admin["access_token"]),
    ).status_code == 403
    assert client.get(
        f"/api/judge/assignments/{sealed_submission['id']}",
        headers=bearer(participant["access_token"]),
    ).status_code == 403


def test_assigned_judge_submits_weighted_evaluation_and_data_persists(api):
    client, TestSession = api
    _, judge, _, submission, assignment = create_judge_assignment(client, TestSession, "weighted")
    response = client.post(
        f"/api/judge/assignments/{assignment['id']}/evaluate",
        headers=bearer(judge["access_token"]),
        json={"overall_feedback": "Strong execution and clear impact.", "scores": RUBRIC_SCORES},
    )

    assert response.status_code == 201
    result = response.json()
    assert result["assignment_id"] == assignment["id"]
    assert result["weighted_score"] == 8.05
    assert result["overall_feedback"] == "Strong execution and clear impact."
    assert len(result["scores"]) == 4
    assert [item["criterion_name"] for item in result["scores"]] == [
        "Innovation & Originality",
        "Technical Execution",
        "Impact & Utility",
        "Craft & Presentation",
    ]
    assert not {"judge_id", "judge_email"}.intersection(result)

    with TestSession() as db:
        stored = db.query(models.Evaluation).filter_by(assignment_id=assignment["id"]).one()
        assert stored.total_weighted_score == Decimal("8.05")
        assert stored.overall_feedback == "Strong execution and clear impact."
        assert len(stored.scores) == 4
        assert stored.assignment.status == models.AssignmentStatus.REVIEWED
        assert stored.assignment.submission.id == submission["id"]
        assert sum(score.score * score.criterion.weight for score in stored.scores) == Decimal("8.05")


def test_evaluation_requires_each_rubric_criterion_exactly_once(api):
    client, TestSession = api
    _, judge, _, _, assignment = create_judge_assignment(client, TestSession, "criteria")
    url = f"/api/judge/assignments/{assignment['id']}/evaluate"
    headers = bearer(judge["access_token"])

    missing = client.post(
        url,
        headers=headers,
        json={"overall_feedback": "Feedback", "scores": RUBRIC_SCORES[:3]},
    )
    assert missing.status_code == 422

    duplicate = [*RUBRIC_SCORES[:3], RUBRIC_SCORES[0]]
    duplicate_response = client.post(
        url,
        headers=headers,
        json={"overall_feedback": "Feedback", "scores": duplicate},
    )
    assert duplicate_response.status_code == 422
    assert duplicate_response.json()["detail"] == "Provide each of the four rubric criteria exactly once."


@pytest.mark.parametrize("score", [-0.01, 10.01, 11])
def test_evaluation_rejects_scores_outside_zero_to_ten(api, score):
    client, TestSession = api
    _, judge, _, _, assignment = create_judge_assignment(client, TestSession, f"bounds-{str(score).replace('.', '-')}")
    scores = [dict(item) for item in RUBRIC_SCORES]
    scores[0]["score"] = score
    response = client.post(
        f"/api/judge/assignments/{assignment['id']}/evaluate",
        headers=bearer(judge["access_token"]),
        json={"overall_feedback": "Feedback", "scores": scores},
    )
    assert response.status_code == 422


def test_evaluation_decimal_rounding_storage_and_timestamp_serialization(api):
    client, TestSession = api
    _, judge, _, _, assignment = create_judge_assignment(client, TestSession, "precision-edge")
    scores = [
        {"criterion_name": "Innovation & Originality", "score": "0.02"},
        {"criterion_name": "Technical Execution", "score": "0.00"},
        {"criterion_name": "Impact & Utility", "score": "0.00"},
        {"criterion_name": "Craft & Presentation", "score": "0.00"},
    ]
    url = f"/api/judge/assignments/{assignment['id']}/evaluate"
    headers = bearer(judge["access_token"])

    excess_precision = [dict(item) for item in scores]
    excess_precision[0]["score"] = "0.001"
    rejected = client.post(
        url,
        headers=headers,
        json={"overall_feedback": "Precision check", "scores": excess_precision},
    )
    assert rejected.status_code == 422

    accepted = client.post(
        url,
        headers=headers,
        json={
            "overall_feedback": "Half-cent rounding check",
            "scores": scores,
            "weighted_score": 9.99,
        },
    )
    assert accepted.status_code == 201
    result = accepted.json()
    assert result["weighted_score"] == 0.01
    assert result["scores"][0]["score"] == 0.02
    evaluated_at = datetime.fromisoformat(result["evaluated_at"])
    assert evaluated_at.tzinfo is not None
    assert result["evaluated_at"].endswith("Z")
    assert Decimal("0.02") * Decimal("0.25").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("0.005")

    with TestSession() as db:
        stored = db.query(models.Evaluation).filter_by(assignment_id=assignment["id"]).one()
        stored_score = next(
            row for row in stored.scores if row.criterion.name == "Innovation & Originality"
        )
        assert stored.total_weighted_score == Decimal("0.01")
        assert stored_score.score == Decimal("0.02")


def test_failed_evaluation_rolls_back_evaluation_scores_and_assignment_status(api):
    client, TestSession = api
    _, judge, _, _, assignment = create_judge_assignment(client, TestSession, "evaluation-rollback")

    def reject_score_insert(_mapper, _connection, _target):
        raise IntegrityError("injected test failure", {}, RuntimeError("forced rollback"))

    event.listen(models.CriterionScore, "before_insert", reject_score_insert)
    non_raising_client = TestClient(app, raise_server_exceptions=False)
    try:
        response = non_raising_client.post(
            f"/api/judge/assignments/{assignment['id']}/evaluate",
            headers=bearer(judge["access_token"]),
            json={"overall_feedback": "Must roll back", "scores": RUBRIC_SCORES},
        )
    finally:
        event.remove(models.CriterionScore, "before_insert", reject_score_insert)

    assert response.status_code == 500
    with TestSession() as db:
        stored_assignment = db.get(models.JudgeAssignment, assignment["id"])
        assert stored_assignment.evaluation is None
        assert stored_assignment.status == models.AssignmentStatus.PENDING
        assert db.query(models.Evaluation).filter_by(assignment_id=assignment["id"]).count() == 0


def test_only_assigned_judge_can_evaluate_and_roles_cannot_impersonate(api):
    client, TestSession = api
    admin, judge, participant, _, assignment = create_judge_assignment(client, TestSession, "roles")
    other_judge = create_role_user(TestSession, "roles-other-judge@example.com", UserRole.JUDGE)
    url = f"/api/judge/assignments/{assignment['id']}/evaluate"
    payload = {"overall_feedback": "Feedback", "scores": RUBRIC_SCORES}

    assert client.post(url, headers=bearer(other_judge["access_token"]), json=payload).status_code == 404
    assert client.post(url, headers=bearer(participant["access_token"]), json=payload).status_code == 403
    assert client.post(url, headers=bearer(admin["access_token"]), json=payload).status_code == 403
    assert client.post(url, json=payload).status_code == 401


def test_duplicate_evaluation_is_rejected_without_revision_support(api):
    client, TestSession = api
    _, judge, _, _, assignment = create_judge_assignment(client, TestSession, "duplicate-evaluation")
    url = f"/api/judge/assignments/{assignment['id']}/evaluate"
    payload = {"overall_feedback": "Feedback", "scores": RUBRIC_SCORES}
    headers = bearer(judge["access_token"])

    assert client.post(url, headers=headers, json=payload).status_code == 201
    duplicate = client.post(url, headers=headers, json=payload)
    assert duplicate.status_code == 409
    assert "revisions are not supported" in duplicate.json()["detail"]


def test_assigned_judge_retrieves_evaluation_and_unauthorized_users_cannot(api):
    client, TestSession = api
    admin, judge, participant, _, assignment = create_judge_assignment(client, TestSession, "evaluation-access")
    other_judge = create_role_user(TestSession, "evaluation-access-other@example.com", UserRole.JUDGE)
    url = f"/api/judge/assignments/{assignment['id']}/evaluation"
    headers = bearer(judge["access_token"])

    not_submitted = client.get(url, headers=headers)
    assert not_submitted.status_code == 404
    assert not_submitted.json()["detail"] == "No evaluation has been submitted for this assignment."

    assert client.post(
        f"/api/judge/assignments/{assignment['id']}/evaluate",
        headers=headers,
        json={"overall_feedback": "Feedback", "scores": RUBRIC_SCORES},
    ).status_code == 201
    own = client.get(url, headers=headers)
    assert own.status_code == 200
    assert own.json()["weighted_score"] == 8.05
    assert own.json()["overall_feedback"] == "Feedback"
    assert client.get(url, headers=bearer(other_judge["access_token"])).status_code == 404
    assert client.get(url, headers=bearer(participant["access_token"])).status_code == 403
    assert client.get(url, headers=bearer(admin["access_token"])).status_code == 403
    assert client.get(url).status_code == 401


def test_admin_lists_evaluation_overview_and_participants_are_denied(api):
    client, TestSession = api
    admin, judge, participant, submission, assignment = create_judge_assignment(
        client, TestSession, "admin-overview"
    )
    response = client.post(
        f"/api/judge/assignments/{assignment['id']}/evaluate",
        headers=bearer(judge["access_token"]),
        json={"overall_feedback": "Review feedback", "scores": RUBRIC_SCORES},
    )
    assert response.status_code == 201

    overview = client.get("/api/admin/evaluations", headers=bearer(admin["access_token"]))
    assert overview.status_code == 200
    assert len(overview.json()) == 1
    item = overview.json()[0]
    assert item["id"] == response.json()["id"]
    assert item["submission_id"] == submission["id"]
    assert item["judge_id"] == judge["id"]
    assert item["is_finalized"] is True
    assert item["weighted_score"] == 8.05
    assert item["overall_feedback"] == "Review feedback"
    assert item["evaluated_at"]
    assert len(item["scores"]) == 4
    assert client.get("/api/admin/evaluations", headers=bearer(participant["access_token"])).status_code == 403
    assert client.get("/api/admin/evaluations", headers=bearer(judge["access_token"])).status_code == 403
    assert client.get("/api/admin/evaluations").status_code == 401


def test_admin_evaluation_overview_exposes_unfinalized_status(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "admin-unfinalized-overview@example.com", UserRole.ADMIN)
    submission_id = seed_leaderboard_submission(
        TestSession,
        "admin-unfinalized-overview",
        "Admin overview",
        {name: 8 for name in LEADERBOARD_WEIGHTS},
        finalized=False,
    )

    overview = client.get("/api/admin/evaluations", headers=bearer(admin["access_token"]))
    assert overview.status_code == 200
    submission_evaluations = [item for item in overview.json() if item["submission_id"] == submission_id]
    assert len(submission_evaluations) == 3
    assert all(item["is_finalized"] is False for item in submission_evaluations)


def test_admin_evaluation_list_serializes_null_evaluated_at_and_preserves_database_value(api):
    client, TestSession = api
    admin, judge, _, _, assignment = create_judge_assignment(
        client, TestSession, "admin-null-evaluated-at"
    )
    submitted = client.post(
        f"/api/judge/assignments/{assignment['id']}/evaluate",
        headers=bearer(judge["access_token"]),
        json={"overall_feedback": "Historical evaluation", "scores": RUBRIC_SCORES},
    )
    assert submitted.status_code == 201

    with TestSession() as db:
        evaluation = db.query(Evaluation).filter_by(assignment_id=assignment["id"]).one()
        evaluation.evaluated_at = None
        db.commit()
        evaluation_id = evaluation.id

    response = client.get("/api/admin/evaluations", headers=bearer(admin["access_token"]))

    assert response.status_code == 200
    serialized = next(item for item in response.json() if item["id"] == evaluation_id)
    assert serialized["evaluated_at"] is None
    with TestSession() as db:
        assert db.get(Evaluation, evaluation_id).evaluated_at is None


def test_admin_evaluation_list_handles_mixed_null_and_normal_timestamps(api):
    client, TestSession = api
    admin, judge_with_null, _, _, null_assignment = create_judge_assignment(
        client, TestSession, "admin-mixed-null-time-a"
    )
    _, judge_with_time, _, _, timed_assignment = create_judge_assignment(
        client, TestSession, "admin-mixed-null-time-b"
    )
    for judge, assignment in (
        (judge_with_null, null_assignment),
        (judge_with_time, timed_assignment),
    ):
        created = client.post(
            f"/api/judge/assignments/{assignment['id']}/evaluate",
            headers=bearer(judge["access_token"]),
            json={"overall_feedback": "Evaluation", "scores": RUBRIC_SCORES},
        )
        assert created.status_code == 201

    with TestSession() as db:
        null_evaluation = db.query(Evaluation).filter_by(assignment_id=null_assignment["id"]).one()
        null_evaluation.evaluated_at = None
        db.commit()
        null_id = null_evaluation.id
        timed_id = db.query(Evaluation).filter_by(assignment_id=timed_assignment["id"]).one().id

    response = client.get("/api/admin/evaluations", headers=bearer(admin["access_token"]))

    assert response.status_code == 200
    items = {item["id"]: item for item in response.json()}
    assert items[null_id]["evaluated_at"] is None
    assert items[timed_id]["evaluated_at"].endswith("Z")
    assert datetime.fromisoformat(items[timed_id]["evaluated_at"]).tzinfo is not None
    with TestSession() as db:
        assert db.get(Evaluation, null_id).evaluated_at is None
        assert db.get(Evaluation, timed_id).evaluated_at is not None


def test_assigned_judge_can_retrieve_evaluation_with_null_timestamp(api):
    client, TestSession = api
    _, judge, _, _, assignment = create_judge_assignment(
        client, TestSession, "judge-null-evaluated-at"
    )
    created = client.post(
        f"/api/judge/assignments/{assignment['id']}/evaluate",
        headers=bearer(judge["access_token"]),
        json={"overall_feedback": "Historical evaluation", "scores": RUBRIC_SCORES},
    )
    assert created.status_code == 201

    with TestSession() as db:
        evaluation = db.query(Evaluation).filter_by(assignment_id=assignment["id"]).one()
        evaluation.evaluated_at = None
        db.commit()
        evaluation_id = evaluation.id

    response = client.get(
        f"/api/judge/assignments/{assignment['id']}/evaluation",
        headers=bearer(judge["access_token"]),
    )

    assert response.status_code == 200
    assert response.json()["id"] == evaluation_id
    assert response.json()["evaluated_at"] is None
    with TestSession() as db:
        assert db.get(Evaluation, evaluation_id).evaluated_at is None


def test_evaluation_rejects_invalid_assignment_and_invalid_rubric_weights(api):
    client, TestSession = api
    _, judge, _, _, _ = create_judge_assignment(client, TestSession, "invalid-assignment")
    invalid_id = client.post(
        "/api/judge/assignments/999999/evaluate",
        headers=bearer(judge["access_token"]),
        json={"overall_feedback": "Feedback", "scores": RUBRIC_SCORES},
    )
    assert invalid_id.status_code == 404

    with TestSession() as db:
        criterion = db.query(RubricCriterion).filter_by(name="Technical Execution").one()
        criterion.weight = 0.25
        db.commit()

    _, second_judge, _, _, second_assignment = create_judge_assignment(
        client, TestSession, "invalid-rubric"
    )
    invalid_rubric = client.post(
        f"/api/judge/assignments/{second_assignment['id']}/evaluate",
        headers=bearer(second_judge["access_token"]),
        json={"overall_feedback": "Feedback", "scores": RUBRIC_SCORES},
    )
    assert invalid_rubric.status_code == 500
    assert "rubric configuration is invalid" in invalid_rubric.json()["detail"]


def test_admin_leaderboard_preview_excludes_incomplete_and_requires_admin(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "leaderboard-preview-admin@example.com", UserRole.ADMIN)
    judge = create_role_user(TestSession, "leaderboard-preview-judge@example.com", UserRole.JUDGE)
    participant = register_user(client, "leaderboard-preview-user@example.com").json()
    alpha_id = seed_leaderboard_submission(
        TestSession,
        "preview-alpha",
        "Alpha",
        {
            "Innovation & Originality": 7,
            "Technical Execution": 7,
            "Impact & Utility": 7,
            "Craft & Presentation": 7,
        },
    )
    beta_id = seed_leaderboard_submission(
        TestSession,
        "preview-beta",
        "Beta",
        {
            "Innovation & Originality": 9,
            "Technical Execution": 9,
            "Impact & Utility": 9,
            "Craft & Presentation": 9,
        },
    )
    seed_leaderboard_submission(TestSession, "preview-no-evaluation", "Alpha")
    seed_leaderboard_submission(
        TestSession,
        "preview-unfinalized",
        "Alpha",
        {
            "Innovation & Originality": 10,
            "Technical Execution": 10,
            "Impact & Utility": 10,
            "Craft & Presentation": 10,
        },
        finalized=False,
    )

    preview = client.get(
        "/api/admin/leaderboard/preview", headers=bearer(admin["access_token"])
    )
    assert preview.status_code == 200
    assert {row["submission_id"] for row in preview.json()} == {alpha_id, beta_id}
    assert [row["rank"] for row in preview.json()] == [1, 1]
    alpha = client.get(
        "/api/admin/leaderboard/preview?track=Alpha",
        headers=bearer(admin["access_token"]),
    )
    assert [row["submission_id"] for row in alpha.json()] == [alpha_id]
    assert alpha.json()[0]["weighted_score"] == 7.0
    assert client.get("/api/admin/leaderboard/preview").status_code == 401
    assert client.get(
        "/api/admin/leaderboard/preview", headers=bearer(participant["access_token"])
    ).status_code == 403
    assert client.get(
        "/api/admin/leaderboard/preview", headers=bearer(judge["access_token"])
    ).status_code == 403
    public = client.get("/api/leaderboard")
    assert public.status_code == 200
    assert public.json() == {"published": False, "results": []}


def test_leaderboard_requires_three_final_judge_evaluations_and_averages_them(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "three-review-leaderboard-admin@example.com", UserRole.ADMIN)
    base_scores = {name: 8 for name in LEADERBOARD_WEIGHTS}
    one_review_id = seed_leaderboard_submission(
        TestSession,
        "one-of-three-reviews",
        "Three Review Eligibility",
        base_scores,
        judge_count=3,
        evaluation_count=1,
    )
    two_reviews_id = seed_leaderboard_submission(
        TestSession,
        "two-of-three-reviews",
        "Three Review Eligibility",
        base_scores,
        judge_count=3,
        evaluation_count=2,
    )
    full_review_scores = [
        base_scores,
        {name: 9 for name in LEADERBOARD_WEIGHTS},
        {name: 10 for name in LEADERBOARD_WEIGHTS},
    ]
    three_reviews_id = seed_leaderboard_submission(
        TestSession,
        "three-of-three-reviews",
        "Three Review Eligibility",
        base_scores,
        score_sets=full_review_scores,
    )
    headers = bearer(admin["access_token"])

    preview = client.get("/api/admin/leaderboard/preview", headers=headers)
    assert preview.status_code == 200
    assert [item["submission_id"] for item in preview.json()] == [three_reviews_id]
    assert preview.json()[0]["weighted_score"] == 9.0
    assert one_review_id not in {item["submission_id"] for item in preview.json()}
    assert two_reviews_id not in {item["submission_id"] for item in preview.json()}

    published = client.post("/api/admin/leaderboard/publish", headers=headers)
    assert published.status_code == 200
    assert published.json()["entry_count"] == 1
    public = client.get("/api/leaderboard")
    assert public.status_code == 200
    assert [item["submission_id"] for item in public.json()["results"]] == [three_reviews_id]
    assert public.json()["results"][0]["weighted_score"] == preview.json()[0]["weighted_score"]


def test_leaderboard_applies_all_tie_breakers_and_competition_ranks(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "leaderboard-tie-admin@example.com", UserRole.ADMIN)
    scenarios = [
        ("highest", ("8.10", "8.10", "8.10", "8.10")),
        ("technical", ("6.80", "9.00", "8.00", "8.00")),
        ("innovation", ("9.00", "8.00", "7.00", "8.00")),
        ("impact", ("8.00", "8.00", "9.00", "6.75")),
        ("craft", ("8.00", "8.00", "8.00", "8.01")),
        ("baseline", ("8.00", "8.00", "8.00", "8.00")),
        ("exact-tie", ("8.00", "8.00", "8.00", "8.00")),
    ]
    score_names = tuple(LEADERBOARD_WEIGHTS)
    ids_by_label = {}
    for label, values in scenarios:
        ids_by_label[label] = seed_leaderboard_submission(
            TestSession,
            f"tie-{label}",
            "Ties",
            dict(zip(score_names, values)),
        )

    preview = client.get(
        "/api/admin/leaderboard/preview?track=Ties",
        headers=bearer(admin["access_token"]),
    )
    rows = preview.json()
    assert [row["submission_id"] for row in rows] == [
        ids_by_label["highest"],
        ids_by_label["technical"],
        ids_by_label["innovation"],
        ids_by_label["impact"],
        ids_by_label["craft"],
        ids_by_label["baseline"],
        ids_by_label["exact-tie"],
    ]
    assert [row["rank"] for row in rows] == [1, 2, 3, 4, 5, 6, 6]
    assert rows[-2]["team_name"] < rows[-1]["team_name"]
    assert all(row["weighted_score"] == 8.0 for row in rows[1:])


def test_leaderboard_track_filter_isolated_and_invalid_tracks_rejected(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "leaderboard-track-admin@example.com", UserRole.ADMIN)
    alpha_id = seed_leaderboard_submission(
        TestSession,
        "track-alpha",
        "Open Innovation",
        {
            "Innovation & Originality": 8,
            "Technical Execution": 8,
            "Impact & Utility": 8,
            "Craft & Presentation": 8,
        },
    )
    beta_id = seed_leaderboard_submission(
        TestSession,
        "track-beta",
        "Climate Action",
        {
            "Innovation & Originality": 9,
            "Technical Execution": 9,
            "Impact & Utility": 9,
            "Craft & Presentation": 9,
        },
    )
    headers = bearer(admin["access_token"])

    all_tracks = client.get("/api/admin/leaderboard/preview", headers=headers)
    assert {row["track"] for row in all_tracks.json()} == {"Open Innovation", "Climate Action"}
    assert {row["rank"] for row in all_tracks.json()} == {1}
    preview_page = client.get(
        "/api/admin/leaderboard/preview?limit=1&offset=1", headers=headers
    )
    assert len(preview_page.json()) == 1
    assert preview_page.headers["x-total-count"] == "2"
    filtered = client.get(
        "/api/admin/leaderboard/preview?track=Open%20Innovation", headers=headers
    )
    assert [row["submission_id"] for row in filtered.json()] == [alpha_id]
    assert all(row["track"] == "Open Innovation" for row in filtered.json())
    assert beta_id not in {row["submission_id"] for row in filtered.json()}

    for path in (
        "/api/admin/leaderboard/preview?track=unknown",
        "/api/admin/leaderboard/publish?track=unknown",
        "/api/leaderboard?track=unknown",
    ):
        response = client.get(path, headers=headers) if "/preview?" in path or path.startswith("/api/leaderboard?") else client.post(path, headers=headers)
        assert response.status_code == 404
    blank = client.get("/api/admin/leaderboard/preview?track=%20", headers=headers)
    assert blank.status_code == 422


def test_admin_publishes_all_tracks_publicly_and_unpublishes_without_deleting_history(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "leaderboard-publish-admin@example.com", UserRole.ADMIN)
    alpha_id = seed_leaderboard_submission(
        TestSession,
        "publish-alpha",
        "Alpha Track",
        {
            "Innovation & Originality": 8,
            "Technical Execution": 8,
            "Impact & Utility": 8,
            "Craft & Presentation": 8,
        },
    )
    beta_id = seed_leaderboard_submission(
        TestSession,
        "publish-beta",
        "Beta Track",
        {
            "Innovation & Originality": 9,
            "Technical Execution": 9,
            "Impact & Utility": 9,
            "Craft & Presentation": 9,
        },
    )
    headers = bearer(admin["access_token"])

    published = client.post("/api/admin/leaderboard/publish", headers=headers)
    assert published.status_code == 200
    assert published.json()["published"] is True
    assert published.json()["tracks"] == ["Alpha Track", "Beta Track"]
    assert published.json()["entry_count"] == 2
    public = client.get("/api/leaderboard")
    assert public.status_code == 200
    assert public.json()["published"] is True
    assert {row["submission_id"] for row in public.json()["results"]} == {alpha_id, beta_id}
    public_page = client.get("/api/leaderboard?limit=1&offset=1")
    assert len(public_page.json()["results"]) == 1
    assert public_page.headers["x-total-count"] == "2"
    assert client.get("/api/leaderboard?track=Alpha%20Track").json()["results"][0]["submission_id"] == alpha_id

    republished_alpha = client.post(
        "/api/admin/leaderboard/publish?track=Alpha%20Track", headers=headers
    )
    assert republished_alpha.status_code == 200
    assert republished_alpha.json()["tracks"] == ["Alpha Track"]
    current_all = client.get("/api/leaderboard")
    assert {row["submission_id"] for row in current_all.json()["results"]} == {alpha_id, beta_id}

    unpublished = client.post("/api/admin/leaderboard/unpublish", headers=headers)
    assert unpublished.status_code == 200
    assert unpublished.json()["published"] is False
    assert client.get("/api/leaderboard").json() == {"published": False, "results": []}
    with TestSession() as db:
        assert db.query(LeaderboardPublication).count() == 3
        assert db.query(LeaderboardEntry).count() == 3
        assert db.query(LeaderboardPublication).filter_by(is_published=True).count() == 0


def test_empty_publication_remains_published_with_empty_results(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "empty-publication-admin@example.com", UserRole.ADMIN)
    seed_leaderboard_submission(TestSession, "empty-publication", "Empty Track")
    published = client.post(
        "/api/admin/leaderboard/publish?track=Empty%20Track",
        headers=bearer(admin["access_token"]),
    )
    assert published.status_code == 200
    assert published.json()["published"] is True
    assert published.json()["entry_count"] == 0
    public = client.get("/api/leaderboard?track=Empty%20Track")
    assert public.json() == {"published": True, "results": []}


def test_selected_track_publication_and_unauthorized_publish_controls(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "leaderboard-selected-admin@example.com", UserRole.ADMIN)
    participant = register_user(client, "leaderboard-selected-participant@example.com").json()
    judge = create_role_user(TestSession, "leaderboard-selected-judge@example.com", UserRole.JUDGE)
    submission_id = seed_leaderboard_submission(
        TestSession,
        "selected-track",
        "Selected Track",
        {
            "Innovation & Originality": 7,
            "Technical Execution": 7,
            "Impact & Utility": 7,
            "Craft & Presentation": 7,
        },
    )
    assert client.post("/api/admin/leaderboard/publish").status_code == 401
    assert client.post(
        "/api/admin/leaderboard/publish", headers=bearer(participant["access_token"])
    ).status_code == 403
    assert client.post(
        "/api/admin/leaderboard/unpublish", headers=bearer(judge["access_token"])
    ).status_code == 403

    response = client.post(
        "/api/admin/leaderboard/publish?track=Selected%20Track",
        headers=bearer(admin["access_token"]),
    )
    assert response.status_code == 200
    assert response.json()["tracks"] == ["Selected Track"]
    public = client.get("/api/leaderboard")
    assert public.json()["published"] is True
    assert [row["submission_id"] for row in public.json()["results"]] == [submission_id]

    seed_leaderboard_submission(
        TestSession,
        "selected-unrelated",
        "Unrelated Track",
        {
            "Innovation & Originality": 6,
            "Technical Execution": 6,
            "Impact & Utility": 6,
            "Craft & Presentation": 6,
        },
    )
    client.post("/api/admin/leaderboard/publish", headers=bearer(admin["access_token"]))
    selected_unpublish = client.post(
        "/api/admin/leaderboard/unpublish?track=Selected%20Track",
        headers=bearer(admin["access_token"]),
    )
    assert selected_unpublish.status_code == 200
    assert selected_unpublish.json()["tracks"] == ["Selected Track"]
    public_after_selected_unpublish = client.get("/api/leaderboard")
    assert public_after_selected_unpublish.json()["published"] is True
    assert {row["track"] for row in public_after_selected_unpublish.json()["results"]} == {
        "Unrelated Track"
    }


def test_published_snapshot_is_immutable_until_republished(api):
    client, TestSession = api
    admin = create_role_user(TestSession, "leaderboard-snapshot-admin@example.com", UserRole.ADMIN)
    original_scores = {
        "Innovation & Originality": 8,
        "Technical Execution": 8,
        "Impact & Utility": 8,
        "Craft & Presentation": 8,
    }
    submission_id = seed_leaderboard_submission(
        TestSession,
        "snapshot",
        "Snapshot Track",
        original_scores,
        judge_count=2,
        evaluation_count=2,
    )
    headers = bearer(admin["access_token"])

    first_publish = client.post("/api/admin/leaderboard/publish", headers=headers)
    assert first_publish.status_code == 200
    assert first_publish.json()["entry_count"] == 0
    assert client.get("/api/leaderboard").json()["results"] == []

    new_scores = {
        "Innovation & Originality": 10,
        "Technical Execution": 10,
        "Impact & Utility": 10,
        "Craft & Presentation": 10,
    }
    add_leaderboard_evaluation(TestSession, submission_id, "second-review", new_scores)
    preview = client.get("/api/admin/leaderboard/preview", headers=headers)
    assert preview.json()[0]["weighted_score"] == 8.67
    assert client.get("/api/leaderboard").json()["results"] == []

    second_publish = client.post("/api/admin/leaderboard/publish", headers=headers)
    assert second_publish.status_code == 200
    assert second_publish.json()["publication_ids"] != first_publish.json()["publication_ids"]
    updated_public = client.get("/api/leaderboard").json()["results"][0]
    assert updated_public["weighted_score"] == 8.67

    with TestSession() as db:
        publications = db.query(LeaderboardPublication).order_by(LeaderboardPublication.id).all()
        assert len(publications) == 2
        assert [publication.is_published for publication in publications] == [False, True]
        assert [entry.weighted_score for publication in publications for entry in publication.entries] == [Decimal("8.67")]

    client.post("/api/admin/leaderboard/unpublish", headers=headers)
    assert client.get("/api/leaderboard").json() == {"published": False, "results": []}


def test_redis_rate_limiter_is_shared_and_uses_separate_identity_keys(monkeypatch):
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    first_worker = RedisRateLimitStore("redis://shared")
    second_worker = RedisRateLimitStore("redis://shared")
    assert first_worker.consume("login:ip:shared", 2, 60)[0]
    assert second_worker.consume("login:ip:shared", 2, 60)[0]
    allowed, retry_after = first_worker.consume("login:ip:shared", 2, 60)
    assert not allowed
    assert retry_after > 0
    assert second_worker.consume("login:account:other", 1, 60)[0]
    assert first_worker.consume("login:ip:different-client", 1, 60)[0]


def test_redis_rate_limit_counter_expires_at_configured_window(monkeypatch):
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    first = RedisRateLimitStore("redis://shared")
    second = RedisRateLimitStore("redis://shared")
    assert first.consume("register:ip:window-test", 1, 1)[0]
    assert not second.consume("register:ip:window-test", 1, 1)[0]
    time.sleep(1.1)
    assert second.consume("register:ip:window-test", 1, 1)[0]


def test_registration_rate_limit_is_ip_scoped_and_keys_hide_identity(api, monkeypatch):
    client, _ = api
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    monkeypatch.setattr(rate_limiting_module.settings, "REDIS_URL", "redis://shared")
    monkeypatch.setattr(rate_limiting_module.settings, "REGISTER_IP_LIMIT", 1)
    monkeypatch.setattr(rate_limiting_module, "_store", None)
    store = rate_limiting_module.get_rate_limit_store()
    app.dependency_overrides[get_rate_limit_store] = lambda: store

    first = register_user(client, "register-limit-first@example.com")
    second = register_user(client, "register-limit-second@example.com")

    assert first.status_code == 201
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    keys = [key.decode() if isinstance(key, bytes) else key for key in store.client.keys()]
    assert keys and all("register-limit" not in key for key in keys)
    assert all("testclient" not in key for key in keys)
    assert all(first.json()["access_token"] not in key for key in keys)


@pytest.mark.parametrize(
    ("ip_limit", "user_limit"),
    [(1, 10), (10, 1)],
    ids=["ip-bucket", "user-bucket"],
)
def test_upload_rate_limits_cover_ip_and_authenticated_user(api, monkeypatch, ip_limit, user_limit):
    client, _ = api
    participant = register_user(client, f"upload-limit-{ip_limit}-{user_limit}@example.com").json()
    team = create_team(client, participant["access_token"], "Upload Rate Limit Team").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "Upload Rate Test", "tagline": "Rate test",
            "description": "Verifying shared request limits.",
            "repo_url": "https://github.com/example/upload-rate-test",
        },
    ).json()
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    monkeypatch.setattr(rate_limiting_module.settings, "REDIS_URL", "redis://shared")
    monkeypatch.setattr(rate_limiting_module.settings, "UPLOAD_IP_LIMIT", ip_limit)
    monkeypatch.setattr(rate_limiting_module.settings, "UPLOAD_USER_LIMIT", user_limit)
    monkeypatch.setattr(rate_limiting_module, "_store", None)
    store = rate_limiting_module.get_rate_limit_store()
    app.dependency_overrides[get_rate_limit_store] = lambda: store
    upload_url = f"/api/submissions/{submission['id']}/document"
    headers = bearer(participant["access_token"])

    first = client.post(upload_url, headers=headers, files={"file": ("brief.txt", b"safe", "text/plain")})
    second = client.post(upload_url, headers=headers, files={"file": ("brief.txt", b"safe", "text/plain")})

    assert first.status_code == 200
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    assert "safe" not in second.text
    keys = [key.decode() if isinstance(key, bytes) else key for key in store.client.keys()]
    assert keys and all("upload-limit-" not in key for key in keys)
    assert all("brief.txt" not in key and "safe" not in key for key in keys)
    assert all(participant["access_token"] not in key for key in keys)


def test_malformed_host_cannot_bypass_upload_ip_rate_limit(api, monkeypatch):
    client, _ = api
    participant = register_user(client, "bad-host-upload-limit@example.com").json()
    team = create_team(client, participant["access_token"], "Bad Host Upload Team").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "Bad Host Rate Test", "tagline": "Rate test",
            "description": "Malformed Host values must not bypass path-based upload limits.",
            "repo_url": "https://github.com/example/bad-host-rate-test",
        },
    ).json()
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    monkeypatch.setattr(rate_limiting_module.settings, "REDIS_URL", "redis://shared")
    monkeypatch.setattr(rate_limiting_module.settings, "UPLOAD_IP_LIMIT", 1)
    monkeypatch.setattr(rate_limiting_module.settings, "UPLOAD_USER_LIMIT", 10)
    monkeypatch.setattr(rate_limiting_module, "_store", None)
    store = rate_limiting_module.get_rate_limit_store()
    app.dependency_overrides[get_rate_limit_store] = lambda: store
    upload_url = f"/api/submissions/{submission['id']}/document"
    headers = {
        **bearer(participant["access_token"]),
        "Host": "attacker.example/other?query=",
    }

    first = client.post(upload_url, headers=headers, files={"file": ("brief.txt", b"safe", "text/plain")})
    second = client.post(upload_url, headers=headers, files={"file": ("brief.txt", b"safe", "text/plain")})

    assert first.status_code == 200
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1


def test_missing_rate_limit_store_is_allowed_in_development_and_fails_closed_in_production(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    request = Request({"type": "http", "method": "POST", "path": "/test", "headers": [], "client": ("127.0.0.1", 1234)})
    monkeypatch.setattr(rate_limiting_module.settings, "ENVIRONMENT", "development")
    assert enforce_rate_limit(
        request, scope="test", identity="123", limit=1, store=None
    ) is None
    monkeypatch.setattr(rate_limiting_module.settings, "ENVIRONMENT", "production")
    with pytest.raises(HTTPException) as error:
        enforce_rate_limit(request, scope="test", identity="123", limit=1, store=None)
    assert error.value.status_code == 503


def test_login_rate_limit_returns_safe_429_and_retry_header(api, monkeypatch):
    client, _ = api
    account = register_user(client, "ratelimit-account@example.com").json()
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    store = RedisRateLimitStore("redis://shared")
    app.dependency_overrides[get_rate_limit_store] = lambda: store
    monkeypatch.setattr(rate_limiting_module.settings, "LOGIN_ACCOUNT_LIMIT", 1)
    monkeypatch.setattr(rate_limiting_module.settings, "LOGIN_IP_LIMIT", 10)
    form = {"username": "ratelimit-account@example.com", "password": "testing-password-123"}
    assert client.post("/api/auth/login", data=form).status_code == 200
    limited = client.post("/api/auth/login", data=form)
    assert limited.status_code == 429
    assert limited.headers["retry-after"]
    assert limited.json()["error"]["code"] == "TOO_MANY_REQUESTS"
    assert "testing-password-123" not in limited.text
    # A second account has an independent account bucket and remains under the IP cap.
    register_user(client, "ratelimit-account-two@example.com")
    other = client.post(
        "/api/auth/login",
            data={"username": "ratelimit-account-two@example.com", "password": "testing-password-123"},
    )
    assert other.status_code == 200


def test_login_ip_rate_limit_applies_across_different_accounts(api, monkeypatch):
    client, _ = api
    register_user(client, "ip-limit-one@example.com")
    register_user(client, "ip-limit-two@example.com")
    server = FakeServer()
    monkeypatch.setattr(
        rate_limiting_module.Redis,
        "from_url",
        lambda *args, **kwargs: FakeRedis(server=server),
    )
    monkeypatch.setattr(rate_limiting_module.settings, "LOGIN_IP_LIMIT", 1)
    monkeypatch.setattr(rate_limiting_module.settings, "LOGIN_ACCOUNT_LIMIT", 10)
    store = RedisRateLimitStore("redis://shared")
    app.dependency_overrides[get_rate_limit_store] = lambda: store

    first = client.post(
        "/api/auth/login",
        data={"username": "ip-limit-one@example.com", "password": "testing-password-123"},
    )
    second = client.post(
        "/api/auth/login",
        data={"username": "ip-limit-two@example.com", "password": "testing-password-123"},
    )

    assert first.status_code == 200
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    assert "testing-password-123" not in second.text


def test_rate_limit_backend_failure_fails_closed_without_details(api):
    client, _ = api
    register_user(client, "redis-failure@example.com")

    class BrokenStore:
        def consume(self, key, limit, window_seconds):
            raise RuntimeError("redis://user:password@secret-host")

    app.dependency_overrides[get_rate_limit_store] = lambda: BrokenStore()
    response = client.post(
        "/api/auth/login",
        data={"username": "redis-failure@example.com", "password": "dont-log-this"},
    )
    assert response.status_code == 503
    assert "secret-host" not in response.text
    assert "dont-log-this" not in response.text


def test_upload_scanner_infected_unavailable_and_pending_states_fail_closed(api, tmp_path):
    client, TestSession = api
    participant = register_user(client, "scanner-test@example.com").json()
    team = create_team(client, participant["access_token"], "Scanner Test Clan").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "Scanner Submission", "tagline": "Security test",
            "description": "Checking fail closed scanning behaviour.",
            "repo_url": "https://github.com/example/scanner",
        },
    ).json()

    class InfectedScanner:
        def scan(self, source_path):
            return ScanResult(ScanState.INFECTED, "test-signature")

    app.dependency_overrides[get_scanner] = lambda: InfectedScanner()
    headers = bearer(participant["access_token"])
    infected = client.post(
        f"/api/submissions/{submission['id']}/document", headers=headers,
        files={"file": ("deck.txt", b"safe-looking text", "text/plain")},
    )
    assert infected.status_code == 400
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        assert stored.document_scan_status == ScanState.INFECTED.value
        assert stored.document_url is None

    app.dependency_overrides[get_scanner] = lambda: CleanTestScanner()
    uploaded = client.post(
        f"/api/submissions/{submission['id']}/document", headers=headers,
        files={"file": ("deck.txt", b"safe-looking text", "text/plain")},
    )
    assert uploaded.status_code == 200
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        stored.document_scan_status = ScanState.PENDING.value
        db.commit()
    assert client.get(uploaded.json()["document_url"], headers=headers).status_code == 404

    class FailedScanner:
        def scan(self, source_path):
            return ScanResult(ScanState.FAILED)

    app.dependency_overrides[get_scanner] = lambda: FailedScanner()
    failed = client.post(
        f"/api/submissions/{submission['id']}/document", headers=headers,
        files={"file": ("failed.txt", b"scanner failure", "text/plain")},
    )
    assert failed.status_code == 503
    with TestSession() as db:
        assert db.get(Submission, submission["id"]).document_scan_status == ScanState.FAILED.value

    app.dependency_overrides[get_scanner] = lambda: None
    unavailable = client.post(
        f"/api/submissions/{submission['id']}/document", headers=headers,
        files={"file": ("other.txt", b"another file", "text/plain")},
    )
    assert unavailable.status_code == 503


def test_failed_clamav_connection_is_not_clean_and_logs_only_safe_context(monkeypatch, tmp_path, caplog):
    import socket
    from app.malware import ClamAVScanner

    source = tmp_path / "synthetic.txt"
    source.write_bytes(b"synthetic private fixture")

    def timeout(*args, **kwargs):
        raise socket.timeout("synthetic timeout containing no file data")

    monkeypatch.setattr("app.malware.socket.create_connection", timeout)
    with caplog.at_level(logging.WARNING, logger="app.malware"):
        result = ClamAVScanner("127.0.0.1", 3310, timeout=0.01).scan(source)

    assert result.state == ScanState.FAILED
    assert "malware_scan_failed" in caplog.text
    assert "failed" in caplog.text
    assert "synthetic private fixture" not in caplog.text
    assert "synthetic.txt" not in caplog.text
    assert "synthetic timeout containing" not in caplog.text


def test_clamav_scan_enforces_one_deadline_across_socket_operations(monkeypatch, tmp_path):
    import socket
    import app.malware as malware_module
    from app.malware import ClamAVScanner

    source = tmp_path / "synthetic.txt"
    source.write_bytes(b"synthetic payload")
    clock = [0.0]
    socket_timeouts = []
    connect_timeouts = []

    class SlowSocket:
        current_timeout = 0.0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def settimeout(self, timeout):
            self.current_timeout = timeout
            socket_timeouts.append(timeout)

        def sendall(self, _data):
            operation_duration = 0.4
            if operation_duration > self.current_timeout:
                clock[0] += self.current_timeout
                raise socket.timeout("slow synthetic daemon")
            clock[0] += operation_duration

        def recv(self, _size):
            return b"stream: OK\0"

    def create_connection(_address, timeout):
        connect_timeouts.append(timeout)
        return SlowSocket()

    monkeypatch.setattr(malware_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(malware_module.socket, "create_connection", create_connection)
    result = ClamAVScanner("127.0.0.1", 3310, timeout=1.0).scan(source)

    assert result.state == ScanState.FAILED
    assert connect_timeouts == [1.0]
    assert socket_timeouts == pytest.approx([1.0, 0.6, 0.2])
    assert clock[0] == pytest.approx(1.0)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_clamav_scanner_rejects_unbounded_timeout_values(timeout):
    from app.malware import ClamAVScanner

    with pytest.raises(ValueError, match="positive and finite"):
        ClamAVScanner("127.0.0.1", 3310, timeout=timeout)


@pytest.mark.parametrize("timeout", [0, 301, float("inf"), float("nan")])
def test_clamav_timeout_setting_is_bounded(timeout):
    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="test",
            DATABASE_URL="sqlite:///clamav-timeout-test.sqlite3",
            CLAMAV_SCAN_TIMEOUT_SECONDS=timeout,
        )


def test_clamav_protocol_results_log_state_without_file_content(monkeypatch, tmp_path, caplog):
    from app.malware import ClamAVScanner

    source = tmp_path / "fixture-name.txt"
    source.write_bytes(b"synthetic fixture contents")

    class ProtocolSocket:
        def __init__(self, response):
            self.response = response

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def sendall(self, _data):
            pass

        def settimeout(self, _timeout):
            pass

        def recv(self, _size):
            response, self.response = self.response, b""
            return response

    scanner = ClamAVScanner("127.0.0.1", 3310)
    monkeypatch.setattr(
        "app.malware.socket.create_connection",
        lambda *args, **kwargs: ProtocolSocket(b"stream: OK\0"),
    )
    with caplog.at_level(logging.INFO, logger="app.malware"):
        clean = scanner.scan(source)
    assert clean.state == ScanState.CLEAN

    monkeypatch.setattr(
        "app.malware.socket.create_connection",
        lambda *args, **kwargs: ProtocolSocket(b"stream: Synthetic-Test-Signature FOUND\0"),
    )
    with caplog.at_level(logging.WARNING, logger="app.malware"):
        infected = scanner.scan(source)
    assert infected.state == ScanState.INFECTED
    scan_records = [record for record in caplog.records if record.name == "app.malware"]
    assert {getattr(record, "scan_state", None) for record in scan_records} >= {"clean", "infected"}
    assert "synthetic fixture contents" not in caplog.text
    assert "fixture-name.txt" not in caplog.text
    assert "Synthetic-Test-Signature" not in caplog.text


def test_clamav_timeout_during_upload_records_failed_state_and_never_marks_clean(
    api, monkeypatch, tmp_path
):
    import socket
    from app.malware import ClamAVScanner

    client, TestSession = api
    participant = register_user(client, "clamav-timeout-upload@example.com").json()
    team = create_team(client, participant["access_token"], "ClamAV Timeout Team").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "Timeout Fixture", "tagline": "Timeout",
            "description": "A synthetic scanner timeout test.",
            "repo_url": "https://github.com/example/clamav-timeout",
        },
    ).json()

    def timeout(*args, **kwargs):
        raise socket.timeout("synthetic scanner timeout")

    monkeypatch.setattr("app.malware.socket.create_connection", timeout)
    app.dependency_overrides[get_scanner] = lambda: ClamAVScanner("127.0.0.1", 3310, 0.01)
    response = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=bearer(participant["access_token"]),
        files={"file": ("timeout.txt", b"synthetic fixture", "text/plain")},
    )

    assert response.status_code == 503
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        assert stored.document_scan_status == ScanState.FAILED.value
        assert stored.document_url is None


def test_private_download_missing_object_and_storage_errors_are_safe(api, caplog):
    client, TestSession = api
    participant = register_user(client, "storage-error@example.com").json()
    team = create_team(client, participant["access_token"], "Storage Error Team").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "Storage Fixture", "tagline": "Storage",
            "description": "Testing missing object and safe storage errors.",
            "repo_url": "https://github.com/example/storage-errors",
        },
    ).json()
    uploaded = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=bearer(participant["access_token"]),
        files={"file": ("private.txt", b"synthetic storage fixture", "text/plain")},
    )
    assert uploaded.status_code == 200
    filename = Path(uploaded.json()["document_url"]).name
    storage = LocalPrivateStorage(submissions_router.UPLOAD_DIR)
    storage.delete(filename)
    missing = client.get(
        uploaded.json()["document_url"], headers=bearer(participant["access_token"])
    )
    assert missing.status_code == 404

    class BrokenStorage:
        def exists(self, key):
            raise RuntimeError("private storage credentials and endpoint must stay hidden")

    previous_storage = app.dependency_overrides.get(submissions_router.get_document_storage)
    app.dependency_overrides[submissions_router.get_document_storage] = lambda: BrokenStorage()
    try:
        with caplog.at_level(logging.ERROR, logger="app.errors"):
            failed = TestClient(app, raise_server_exceptions=False).get(
                uploaded.json()["document_url"], headers=bearer(participant["access_token"])
            )
    finally:
        if previous_storage is None:
            app.dependency_overrides.pop(submissions_router.get_document_storage, None)
        else:
            app.dependency_overrides[submissions_router.get_document_storage] = previous_storage
    assert failed.status_code == 503
    assert "credentials" not in failed.text
    assert "private storage credentials" not in caplog.text


@pytest.mark.parametrize(("s3_status", "s3_code"), [(403, "AccessDenied"), (500, "InternalError")])
def test_s3_permission_and_server_errors_return_safe_service_unavailable(
    api, monkeypatch, caplog, s3_status, s3_code
):
    from botocore.exceptions import ClientError
    import app.storage as storage_module

    client, _ = api
    participant = register_user(client, f"s3-error-{s3_status}@example.com").json()
    team = create_team(client, participant["access_token"], f"S3 Error Team {s3_status}").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "S3 Error", "tagline": "S3 Error",
            "description": "Test safe S3 failure mapping.",
            "repo_url": "https://github.com/example/s3-error",
        },
    ).json()
    uploaded = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=bearer(participant["access_token"]),
        files={"file": ("private.txt", b"synthetic private object", "text/plain")},
    )
    assert uploaded.status_code == 200

    class ErrorS3:
        def head_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": s3_code, "Message": "s3-sensitive-error-marker"},
                    "ResponseMetadata": {"HTTPStatusCode": s3_status},
                },
                "HeadObject",
            )

    monkeypatch.setattr(storage_module.boto3, "client", lambda *_args, **_kwargs: ErrorS3())
    s3_storage = storage_module.S3PrivateStorage(
        "private-test-bucket", "us-east-1", "https://s3.example"
    )
    app.dependency_overrides[submissions_router.get_document_storage] = lambda: s3_storage
    try:
        with caplog.at_level(logging.WARNING, logger="app.uploads"):
            response = client.get(
                uploaded.json()["document_url"],
                headers=bearer(participant["access_token"]),
            )
    finally:
        app.dependency_overrides.pop(submissions_router.get_document_storage, None)

    assert response.status_code == 503
    assert "s3-sensitive-error-marker" not in response.text
    assert "s3-sensitive-error-marker" not in caplog.text


@pytest.mark.parametrize("failure_point", ["quarantine", "promotion"])
def test_s3_failed_upload_and_promotion_clean_candidate_objects(api, failure_point):
    client, TestSession = api
    participant = register_user(client, f"s3-write-failure-{failure_point}@example.com").json()
    team = create_team(client, participant["access_token"], f"S3 Write {failure_point}").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "S3 Write Failure", "tagline": "S3 Write",
            "description": "Test failed S3 upload cleanup.",
            "repo_url": "https://github.com/example/s3-write-failure",
        },
    ).json()

    class FailingStorage:
        def __init__(self):
            self.objects = {}

        def put_file(self, key, source_path):
            self.objects[key] = Path(source_path).read_bytes()
            should_fail = (
                failure_point == "quarantine" and key.startswith("quarantine/")
            ) or (failure_point == "promotion" and not key.startswith("quarantine/"))
            if should_fail:
                raise RuntimeError("s3-sensitive-write-marker")

        def delete(self, key):
            self.objects.pop(key, None)

        def exists(self, key):
            return key in self.objects

        def open_stream(self, key):
            return iter((self.objects[key],))

    storage = FailingStorage()
    app.dependency_overrides[submissions_router.get_document_storage] = lambda: storage
    try:
        response = client.post(
            f"/api/submissions/{submission['id']}/document",
            headers=bearer(participant["access_token"]),
            files={"file": ("private.txt", b"synthetic S3 fixture", "text/plain")},
        )
    finally:
        app.dependency_overrides.pop(submissions_router.get_document_storage, None)

    assert response.status_code == 503
    assert "s3-sensitive-write-marker" not in response.text
    assert storage.objects == {}
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        assert stored.document_scan_status == ScanState.FAILED.value
        assert stored.document_url is None


def test_failed_s3_scan_keeps_candidate_inaccessible(api):
    client, TestSession = api
    participant = register_user(client, "s3-scan-failure@example.com").json()
    team = create_team(client, participant["access_token"], "S3 Scan Failure Team").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "S3 Scan Failure", "tagline": "Scan failure",
            "description": "A failed scan must never expose an object.",
            "repo_url": "https://github.com/example/s3-scan-failure",
        },
    ).json()

    class MemoryStorage:
        def __init__(self):
            self.objects = {}
            self.keys = []

        def put_file(self, key, source_path):
            self.keys.append(key)
            self.objects[key] = Path(source_path).read_bytes()

        def delete(self, key):
            self.objects.pop(key, None)

        def exists(self, key):
            return key in self.objects

        def open_stream(self, key):
            return iter((self.objects[key],))

    class FailedScanner:
        def scan(self, _source_path):
            raise TimeoutError("scanner-sensitive-marker")

    storage = MemoryStorage()
    app.dependency_overrides[submissions_router.get_document_storage] = lambda: storage
    app.dependency_overrides[get_scanner] = lambda: FailedScanner()
    try:
        response = client.post(
            f"/api/submissions/{submission['id']}/document",
            headers=bearer(participant["access_token"]),
            files={"file": ("failed-scan.txt", b"synthetic S3 scan fixture", "text/plain")},
        )
        candidate_filename = Path(storage.keys[0]).name
        download = client.get(
            f"/uploads/scroll_docs/{candidate_filename}",
            headers=bearer(participant["access_token"]),
        )
    finally:
        app.dependency_overrides.pop(submissions_router.get_document_storage, None)
        app.dependency_overrides.pop(get_scanner, None)

    assert response.status_code == 503
    assert "scanner-sensitive-marker" not in response.text
    assert storage.objects == {}
    assert download.status_code == 404
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        assert stored.document_scan_status == ScanState.FAILED.value
        assert stored.document_url is None


def test_failed_s3_replacement_keeps_previous_clean_document_downloadable(api):
    client, TestSession = api
    participant = register_user(client, "s3-replacement@example.com").json()
    team = create_team(client, participant["access_token"], "S3 Replacement Team").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "S3 Replacement", "tagline": "Replacement",
            "description": "Preserve the previous clean document on failure.",
            "repo_url": "https://github.com/example/s3-replacement",
        },
    ).json()

    class ReplacementStorage:
        def __init__(self):
            self.objects = {}
            self.fail_promotion = False

        def put_file(self, key, source_path):
            self.objects[key] = Path(source_path).read_bytes()
            if self.fail_promotion and not key.startswith("quarantine/"):
                raise RuntimeError("s3-sensitive-promotion-marker")

        def delete(self, key):
            self.objects.pop(key, None)

        def exists(self, key):
            return key in self.objects

        def open_stream(self, key):
            return iter((self.objects[key],))

    storage = ReplacementStorage()
    app.dependency_overrides[submissions_router.get_document_storage] = lambda: storage
    headers = bearer(participant["access_token"])
    try:
        first = client.post(
            f"/api/submissions/{submission['id']}/document",
            headers=headers,
            files={"file": ("first.txt", b"first clean file", "text/plain")},
        )
        assert first.status_code == 200
        old_url = first.json()["document_url"]
        old_key = Path(old_url).name
        storage.fail_promotion = True
        failed_replacement = client.post(
            f"/api/submissions/{submission['id']}/document",
            headers=headers,
            files={"file": ("replacement.txt", b"replacement file", "text/plain")},
        )
        old_download = client.get(old_url, headers=headers)
    finally:
        app.dependency_overrides.pop(submissions_router.get_document_storage, None)

    assert failed_replacement.status_code == 503
    assert old_key in storage.objects
    assert old_download.status_code == 200
    assert old_download.content == b"first clean file"
    assert all(not key.startswith("quarantine/") for key in storage.objects)
    assert set(storage.objects) == {old_key}
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        assert stored.document_url == old_url
        assert stored.document_scan_status == ScanState.CLEAN.value


def test_local_private_storage_streams_and_blocks_path_traversal(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"private content")
    storage = LocalPrivateStorage(tmp_path / "private")
    storage.put_file("clean/file.bin", source)
    assert b"".join(storage.open_stream("clean/file.bin")) == b"private content"
    assert storage.metadata("clean/file.bin")["content_length"] == 15
    with pytest.raises(FileExistsError):
        storage.put_file("clean/file.bin", source)
    assert b"".join(storage.open_stream("clean/file.bin")) == b"private content"
    with pytest.raises(ValueError):
        storage.exists("../outside")


@pytest.mark.parametrize("scan_state", ["pending", "infected", "failed", "unscanned"])
def test_non_clean_scan_states_are_never_downloadable(api, scan_state):
    client, TestSession = api
    participant = register_user(client, f"download-state-{scan_state}@example.com").json()
    team = create_team(client, participant["access_token"], f"Download State {scan_state}").json()
    submission = client.post(
        "/api/submissions",
        headers=bearer(participant["access_token"]),
        json={
            "team_id": team["id"], "title": "State Fixture", "tagline": "State check",
            "description": "Only a clean scan may download.",
            "repo_url": "https://github.com/example/scan-state",
        },
    ).json()
    uploaded = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=bearer(participant["access_token"]),
        files={"file": ("brief.txt", b"synthetic clean fixture", "text/plain")},
    )
    assert uploaded.status_code == 200
    with TestSession() as db:
        stored = db.get(Submission, submission["id"])
        stored.document_scan_status = scan_state
        db.commit()

    response = client.get(uploaded.json()["document_url"], headers=bearer(participant["access_token"]))

    assert response.status_code == 404


def test_legacy_upload_rescan_dry_run_reports_states_without_modifying_rows_or_files(
    api, monkeypatch, tmp_path
):
    from app import rescan_uploads as rescan_module

    client, TestSession = api
    root = tmp_path / "staged-legacy-private"
    root.mkdir(mode=0o700)
    monkeypatch.setattr(rescan_module, "UPLOAD_DIR", root)
    monkeypatch.setattr(rescan_module, "SessionLocal", TestSession)
    monkeypatch.setattr(
        rescan_module, "build_storage", lambda local_root=None: LocalPrivateStorage(local_root)
    )

    class StagingScanner:
        def scan(self, source_path):
            return {
                b"clean fixture": ScanResult(ScanState.CLEAN),
                b"infected fixture": ScanResult(ScanState.INFECTED, "synthetic-signature"),
                b"failed fixture": ScanResult(ScanState.FAILED),
                b"pending fixture": ScanResult(ScanState.PENDING),
            }[Path(source_path).read_bytes()]

    monkeypatch.setattr(rescan_module, "get_scanner", lambda: StagingScanner())
    fixtures = [
        ("clean", b"clean fixture", True),
        ("infected", b"infected fixture", True),
        ("failed", b"failed fixture", True),
        ("pending", b"pending fixture", True),
        ("missing", b"missing fixture", False),
    ]
    fixture_ids = []
    files_before = {}
    with TestSession() as db:
        owner = User(
            full_name="Rescan Fixture Owner",
            email="rescan-fixture@example.com",
            password_hash="not-used",
            role=UserRole.PARTICIPANT,
        )
        db.add(owner)
        db.flush()
        for index, (label, contents, make_file) in enumerate(fixtures, start=1):
            team = Team(
                name=f"Rescan Fixture Team {label}",
                track="Staging",
                kamon_symbol="mitsudomoe",
                invite_code=f"RS{index:06X}",
                created_by=owner.id,
            )
            db.add(team)
            db.flush()
            filename = f"scroll_{index}_{index:08x}.txt"
            document_url = f"/uploads/scroll_docs/{filename}"
            if make_file:
                (root / filename).write_bytes(contents)
                files_before[filename] = contents
            submission = Submission(
                team_id=team.id,
                title=f"Rescan {label}",
                tagline="Dry-run fixture",
                description="Synthetic isolated rescan record.",
                repo_url="https://example.com/rescan-fixture",
                document_url=document_url,
                document_scan_status=ScanState.UNSCANNED.value,
            )
            db.add(submission)
            db.flush()
            fixture_ids.append(submission.id)

        invalid_team = Team(
            name="Rescan Fixture Invalid Path",
            track="Staging",
            kamon_symbol="mitsudomoe",
            invite_code="RSINVALID",
            created_by=owner.id,
        )
        db.add(invalid_team)
        db.flush()
        invalid_submission = Submission(
            team_id=invalid_team.id,
            title="Invalid path fixture",
            tagline="Dry-run fixture",
            description="Synthetic malformed document key.",
            repo_url="https://example.com/rescan-fixture",
            document_url="/uploads/scroll_docs/../outside.txt",
            document_scan_status=ScanState.UNSCANNED.value,
        )
        db.add(invalid_submission)
        db.flush()
        fixture_ids.append(invalid_submission.id)
        db.commit()

    counts = rescan_module.rescan(apply=False)

    assert counts == {
        "pending": 1,
        "clean": 1,
        "infected": 1,
        "failed": 2,
        "unscanned": 0,
        "missing": 1,
    }
    with TestSession() as db:
        for submission_id in fixture_ids:
            assert db.get(Submission, submission_id).document_scan_status == ScanState.UNSCANNED.value
    assert {name: (root / name).read_bytes() for name in files_before} == files_before


def test_s3_private_storage_adapter_uses_private_keys_and_streams(monkeypatch, tmp_path):
    import io
    from datetime import datetime, timezone
    import app.storage as storage_module
    from botocore.exceptions import ClientError

    class StubS3:
        def __init__(self):
            self.objects = {}

        def upload_file(self, path, bucket, key, ExtraArgs):
            assert bucket == "private-test-bucket"
            assert "ACL" not in ExtraArgs
            self.objects[key] = Path(path).read_bytes()

        def get_object(self, Bucket, Key):
            return {"Body": io.BytesIO(self.objects[Key])}

        def head_object(self, Bucket, Key):
            if Key not in self.objects:
                raise ClientError(
                    {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "HeadObject",
                )
            return {"ContentLength": len(self.objects[Key]), "LastModified": datetime.now(timezone.utc), "ETag": '"etag"'}

        def delete_object(self, Bucket, Key):
            self.objects.pop(Key, None)

        def head_bucket(self, Bucket):
            return {}

    stub = StubS3()
    monkeypatch.setattr(storage_module.boto3, "client", lambda *args, **kwargs: stub)
    monkeypatch.setattr(settings, "S3_PREFIX", "private-docs")
    source = tmp_path / "source.txt"
    source.write_bytes(b"private")
    storage = storage_module.S3PrivateStorage("private-test-bucket", "us-east-1", "https://s3.example")
    storage.put_file("folder/file.txt", source)
    assert b"".join(storage.open_stream("folder/file.txt")) == b"private"
    assert storage.metadata("folder/file.txt")["content_length"] == 7
    assert storage.ping()
    storage.delete("folder/file.txt")
    assert not storage.exists("folder/file.txt")
    assert storage.metadata("folder/file.txt") is None
    with pytest.raises(ValueError):
        storage.exists("../public.txt")


@pytest.mark.parametrize(("http_status", "error_code"), [(403, "AccessDenied"), (500, "InternalError")])
def test_s3_adapter_propagates_permission_and_server_errors(monkeypatch, http_status, error_code):
    from botocore.exceptions import ClientError
    import app.storage as storage_module

    class ErrorS3:
        def head_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": error_code, "Message": "synthetic storage failure"},
                    "ResponseMetadata": {"HTTPStatusCode": http_status},
                },
                "HeadObject",
            )

    monkeypatch.setattr(storage_module.boto3, "client", lambda *_args, **_kwargs: ErrorS3())
    storage = storage_module.S3PrivateStorage(
        "private-test-bucket", "us-east-1", "https://s3.example"
    )
    with pytest.raises(ClientError):
        storage.exists("probe.txt")
    with pytest.raises(ClientError):
        storage.metadata("probe.txt")


def test_utc_datetime_type_normalizes_aware_writes_and_rejects_naive_values():
    from datetime import timedelta, timezone
    from app.models import UTCDateTime

    utc_type = UTCDateTime()
    aware = datetime(2025, 1, 1, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    normalized = utc_type.process_bind_param(aware, type("Dialect", (), {"name": "mysql"})())
    assert normalized == datetime(2025, 1, 1, 0, 0)
    restored = utc_type.process_result_value(normalized, None)
    assert restored.utcoffset() == timedelta(0)
    with pytest.raises(ValueError, match="Naive timestamps"):
        utc_type.process_bind_param(datetime(2025, 1, 1), type("Dialect", (), {"name": "mysql"})())
