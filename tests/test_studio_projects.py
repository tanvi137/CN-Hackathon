import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app import models
from app.auth import hash_password
from app.database import Base, get_db
from app.email_delivery import get_email_delivery
from app.main import app
from app.models import StudentPasswordResetToken, StudioEmailVerificationToken, StudioProject, StudioProjectInvitation, StudioProjectMember, User, UserRole
from app.rate_limiting import get_rate_limit_store


class FakeEmailDelivery:
    def __init__(self):
        self.messages = []

    def send_verification(self, recipient, verification_url):
        self.messages.append((recipient, verification_url))

    def send_password_reset(self, recipient, reset_url):
        self.messages.append((recipient, reset_url))


@pytest.fixture
def studio_api(tmp_path, monkeypatch):
    database_path = tmp_path / "studio_api.sqlite"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    fake_delivery = FakeEmailDelivery()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_rate_limit_store] = lambda: None
    app.dependency_overrides[get_email_delivery] = lambda: fake_delivery
    client = TestClient(app)
    yield client, TestSession, fake_delivery
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_rate_limit_store, None)
    app.dependency_overrides.pop(get_email_delivery, None)
    engine.dispose()


def _register(client, email, full_name="Studio Student"):
    response = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "studio-test-password"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _auth(person):
    return {"Authorization": f"Bearer {person['access_token']}"}


def _project_payload(level="undergraduate_year_1", **overrides):
    payload = {
        "title": "Accessible Field Notes",
        "category": "Education",
        "academic_level": level,
        "academic_period": {"year_label": "2025-2026", "semester_or_term": "Fall"},
        "domain": "Human computer interaction",
        "project_type": "Research prototype",
        "problem_statement": "Students need a reliable way to annotate field observations.",
        "objectives": [
            {"text": "Build an annotation workflow", "success_criteria": ["Save ten notes"]}
        ],
        "proposed_solution": "A small accessible web application for structured notes.",
        "technical_approach": "React client with a documented API.",
        "constraints": ["Use open standards"],
        "evaluation_expectations": ["Test with five representative users"],
        "additional_context": {"intended_users": "First-year students"},
    }
    payload.update(overrides)
    return payload


def _create_project(client, person, payload=None):
    return client.post(
        "/api/studio/projects",
        json=payload or _project_payload(),
        headers=_auth(person),
    )


def _verification_token(fake_delivery, recipient):
    link = [url for email, url in fake_delivery.messages if email == recipient][-1]
    return parse_qs(urlsplit(link).query)["token"][0]


@pytest.mark.parametrize(
    "level",
    [
        "high_school",
        "undergraduate_year_1",
        "undergraduate_year_2",
        "undergraduate_year_3",
        "undergraduate_year_4",
        "masters",
        "phd",
    ],
)
def test_project_creation_accepts_all_academic_levels(studio_api, level):
    client, _, _ = studio_api
    owner = _register(client, f"{level}@example.com")
    response = _create_project(client, owner, _project_payload(level))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["academic_level"] == level
    assert body["category"] == "Education"
    assert body["project_type"] == "Research prototype"
    assert body["objectives"] == _project_payload(level)["objectives"]


def test_required_context_validation_and_optional_fields(studio_api):
    client, _, _ = studio_api
    owner = _register(client, "context-owner@example.com")
    response = _create_project(client, owner, _project_payload(
        academic_period=None,
        technical_approach=None,
        constraints=None,
        evaluation_expectations=None,
        additional_context=None,
    ))
    assert response.status_code == 201, response.text
    assert response.json()["academic_period"] is None
    assert response.json()["constraints"] is None

    invalid_levels = _create_project(client, owner, _project_payload("doctoral"))
    assert invalid_levels.status_code == 422
    missing_core = _project_payload()
    missing_core.pop("domain")
    assert _create_project(client, owner, missing_core).status_code == 422
    blank_objective = _project_payload(objectives=[{"text": "  "}])
    assert _create_project(client, owner, blank_objective).status_code == 422
    too_many_objectives = _project_payload(objectives=[{"text": f"objective {i}"} for i in range(21)])
    assert _create_project(client, owner, too_many_objectives).status_code == 422
    assert _create_project(client, owner, _project_payload(project_type=" ")).status_code == 422


def test_create_and_update_trim_before_minimum_length_validation(studio_api):
    client, _, _ = studio_api
    owner = _register(client, "trim-validation@example.com")

    short_title = _create_project(client, owner, _project_payload(title="  ab "))
    assert short_title.status_code == 422
    short_domain = _create_project(client, owner, _project_payload(domain=" x "))
    assert short_domain.status_code == 422

    valid_create = _create_project(
        client,
        owner,
        _project_payload(title="  A Valid Project  ", domain="  Human Factors  "),
    )
    assert valid_create.status_code == 201, valid_create.text
    assert valid_create.json()["title"] == "A Valid Project"
    assert valid_create.json()["domain"] == "Human Factors"
    assert _create_project(client, owner, _project_payload(technical_approach="   ")).status_code == 422

    project_id = valid_create.json()["id"]
    assert client.patch(
        f"/api/studio/projects/{project_id}",
        json={"title": "  ab "},
        headers=_auth(owner),
    ).status_code == 422
    assert client.patch(
        f"/api/studio/projects/{project_id}",
        json={"domain": " x "},
        headers=_auth(owner),
    ).status_code == 422
    valid_update = client.patch(
        f"/api/studio/projects/{project_id}",
        json={"title": "  Refined Title  ", "domain": "  Robotics  "},
        headers=_auth(owner),
    )
    assert valid_update.status_code == 200, valid_update.text
    assert valid_update.json()["title"] == "Refined Title"
    assert valid_update.json()["domain"] == "Robotics"
    assert client.patch(
        f"/api/studio/projects/{project_id}",
        json={"technical_approach": "   "},
        headers=_auth(owner),
    ).status_code == 422


def test_archived_projects_reject_invitations_but_retain_read_access_and_records(studio_api):
    client, TestSession, _ = studio_api
    owner = _register(client, "archived-owner@example.com")
    editor = _register(client, "archived-editor@example.com")
    viewer = _register(client, "archived-viewer@example.com")
    invitee = _register(client, "archived-invitee@example.com")
    project_id = _create_project(client, owner).json()["id"]
    with TestSession() as db:
        db.add_all([
            StudioProjectMember(project_id=project_id, user_id=editor["user"]["id"], permission="editor", status="active", invited_by_id=owner["user"]["id"]),
            StudioProjectMember(project_id=project_id, user_id=viewer["user"]["id"], permission="viewer", status="active", invited_by_id=owner["user"]["id"]),
            # The invitee verifies via the separately tested email verification workflow.
        ])
        invitee_row = db.query(User).filter_by(id=invitee["user"]["id"]).one()
        invitee_row.email_verified_at = datetime.now(timezone.utc)
        db.commit()

    created_invitation = client.post(
        f"/api/studio/projects/{project_id}/invitations",
        json={"email": invitee["user"]["email"], "permission": "viewer"},
        headers=_auth(owner),
    )
    assert created_invitation.status_code == 201
    invitation = created_invitation.json()
    invitation_token = parse_qs(urlsplit(invitation["invitation_url"]).query)["token"][0]

    assert client.post(f"/api/studio/projects/{project_id}/archive", headers=_auth(owner)).status_code == 200
    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(owner)).status_code == 200
    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(editor)).status_code == 200
    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(viewer)).status_code == 200
    assert client.patch(
        f"/api/studio/projects/{project_id}", json={"title": "Archived edit"}, headers=_auth(editor)
    ).status_code == 409

    for actor in (owner, editor):
        response = client.post(
            f"/api/studio/projects/{project_id}/invitations",
            json={"email": f"new-{actor['user']['id']}@example.com", "permission": "viewer"},
            headers=_auth(actor),
        )
        assert response.status_code == 409

    accepted = client.post(
        "/api/studio/invitations/accept",
        json={"token": invitation_token},
        headers=_auth(invitee),
    )
    assert accepted.status_code == 409
    with TestSession() as db:
        stored = db.query(StudioProjectInvitation).filter_by(id=invitation["id"]).one()
        assert stored.accepted_at is None
        assert stored.revoked_at is None
        assert stored.expires_at.isoformat().startswith(invitation["expires_at"][:19])
        assert db.query(StudioProjectInvitation).filter_by(project_id=project_id).count() == 1


def test_project_permissions_and_revocation(studio_api):
    client, TestSession, _ = studio_api
    owner = _register(client, "permissions-owner@example.com")
    editor = _register(client, "permissions-editor@example.com")
    viewer = _register(client, "permissions-viewer@example.com")
    outsider = _register(client, "permissions-outsider@example.com")
    created = _create_project(client, owner)
    project_id = created.json()["id"]
    with TestSession() as db:
        db.add_all([
            StudioProjectMember(project_id=project_id, user_id=editor["user"]["id"], permission="editor", status="active", invited_by_id=owner["user"]["id"]),
            StudioProjectMember(project_id=project_id, user_id=viewer["user"]["id"], permission="viewer", status="active", invited_by_id=owner["user"]["id"]),
        ])
        admin = User(full_name="Studio Admin", email="studio-admin@example.com", password_hash=hash_password("admin-password"), role=UserRole.ADMIN)
        db.add(admin)
        db.commit()
        admin_id = admin.id

    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(owner)).status_code == 200
    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(editor)).json()["permission"] == "editor"
    assert client.patch(f"/api/studio/projects/{project_id}", json={"title": "Editor update"}, headers=_auth(editor)).status_code == 200
    assert client.patch(f"/api/studio/projects/{project_id}", json={"title": "Viewer update"}, headers=_auth(viewer)).status_code == 403
    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(outsider)).status_code == 404

    with TestSession() as db:
        admin = db.query(User).filter(User.id == admin_id).one()
        admin_token = client.post(
            "/api/auth/login",
            data={"username": admin.email, "password": "admin-password"},
        ).json()["access_token"]
    assert client.get(f"/api/studio/projects/{project_id}", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 403

    invite_viewer = client.post(
        f"/api/studio/projects/{project_id}/invitations",
        json={"email": "new-viewer@example.com", "permission": "viewer"},
        headers=_auth(editor),
    )
    assert invite_viewer.status_code == 201, invite_viewer.text
    invite_editor = client.post(
        f"/api/studio/projects/{project_id}/invitations",
        json={"email": "new-editor@example.com", "permission": "editor"},
        headers=_auth(editor),
    )
    assert invite_editor.status_code == 403
    member_id = next(m["id"] for m in client.get(
        f"/api/studio/projects/{project_id}/members", headers=_auth(owner)
    ).json() if m["user_id"] == viewer["user"]["id"])
    assert client.delete(
        f"/api/studio/projects/{project_id}/members/{member_id}", headers=_auth(owner)
    ).status_code == 204
    assert client.get(f"/api/studio/projects/{project_id}", headers=_auth(viewer)).status_code == 404
    assert client.post(f"/api/studio/projects/{project_id}/archive", headers=_auth(editor)).status_code == 403
    assert client.post(f"/api/studio/projects/{project_id}/archive", headers=_auth(owner)).status_code == 200
    assert client.patch(f"/api/studio/projects/{project_id}", json={"title": "Archived"}, headers=_auth(owner)).status_code == 409


def test_invitation_requires_verified_matching_email_and_is_one_time(studio_api):
    client, TestSession, _ = studio_api
    owner = _register(client, "invite-owner@example.com")
    invitee = _register(client, "invitee@example.com")
    created = _create_project(client, owner)
    project_id = created.json()["id"]
    invitation_response = client.post(
        f"/api/studio/projects/{project_id}/invitations",
        json={"email": "INVITEE@example.com", "permission": "editor"},
        headers=_auth(owner),
    )
    assert invitation_response.status_code == 201, invitation_response.text
    invitation = invitation_response.json()
    token = parse_qs(urlsplit(invitation["invitation_url"]).query)["token"][0]
    with TestSession() as db:
        stored = db.query(StudioProjectInvitation).filter_by(id=invitation["id"]).one()
        assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert token not in stored.token_hash
    unverified = client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(invitee))
    assert unverified.status_code == 403

    with TestSession() as db:
        user = db.query(User).filter_by(id=invitee["user"]["id"]).one()
        user.email_verified_at = datetime.now(timezone.utc)
        db.commit()
    accepted = client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(invitee))
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["permission"] == "editor"
    replay = client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(invitee))
    assert replay.status_code == 400


def test_registration_login_verification_and_invitation_flow(studio_api):
    client, sessions, delivery = studio_api
    owner = _register(client, "flow-owner@example.com")
    project_id = _create_project(client, owner).json()["id"]
    invite = client.post(
        f"/api/studio/projects/{project_id}/invitations",
        json={"email": "flow-student@example.com", "permission": "viewer"},
        headers=_auth(owner),
    )
    assert invite.status_code == 201
    token = parse_qs(urlsplit(invite.json()["invitation_url"]).query)["token"][0]
    student = _register(client, "flow-student@example.com")
    duplicate = client.post("/api/auth/register", json={
        "full_name": "Another Name", "email": "FLOW-STUDENT@example.com", "password": "other-test-password",
    })
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"] == "Unable to create an account with these details."
    assert client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(student)).status_code == 403
    assert client.post("/api/auth/email-verification/request", headers=_auth(student)).status_code == 202
    verify_token = _verification_token(delivery, "flow-student@example.com")
    assert client.post("/api/auth/email-verification/confirm", json={"token": verify_token}).status_code == 200
    login = client.post("/api/auth/login", data={"username": "FLOW-STUDENT@example.com", "password": "studio-test-password"})
    assert login.status_code == 200
    assert login.json()["user"]["id"] == student["user"]["id"]
    assert client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(login.json())).status_code == 200
    with sessions() as db:
        assert db.query(User).filter_by(email="flow-student@example.com").count() == 1


def test_registration_validation_and_inactive_login_are_safe(studio_api):
    client, sessions, _ = studio_api
    invalid = client.post("/api/auth/register", json={
        "full_name": "  x  ", "email": "not-an-email", "password": "",
    })
    assert invalid.status_code == 422
    assert {issue["location"][-1] for issue in invalid.json()["detail"]} == {"full_name", "email", "password"}
    assert all("input" not in issue for issue in invalid.json()["detail"])
    student = _register(client, "inactive-flow@example.com")
    with sessions() as db:
        db.get(User, student["user"]["id"]).is_active = False
        db.commit()
    inactive = client.post("/api/auth/login", data={"username": "inactive-flow@example.com", "password": "studio-test-password"})
    missing = client.post("/api/auth/login", data={"username": "missing-flow@example.com", "password": "studio-test-password"})
    assert inactive.status_code == missing.status_code == 401
    assert inactive.json() == missing.json()


def test_student_password_reset_revokes_sessions_and_is_single_use(studio_api, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "PUBLIC_APP_URL", "http://localhost:5174")
    client, sessions, delivery = studio_api
    student = _register(client, "reset-student@example.com")
    request = lambda email: client.post("/api/auth/password-reset/request", json={"email": email})
    known = request("reset-student@example.com")
    unknown = request("unknown-reset@example.com")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    link = [url for email, url in delivery.messages if email == "reset-student@example.com"][-1]
    token = parse_qs(urlsplit(link).fragment)["token"][0]
    with sessions() as db:
        record = db.query(StudentPasswordResetToken).one()
        assert record.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert record.expires_at - record.created_at == timedelta(minutes=30)
    body = {"token": token, "password": "new-test-password", "confirm_password": "new-test-password"}
    mismatch = client.post("/api/auth/password-reset/confirm", json={**body, "confirm_password": "different"})
    assert mismatch.status_code == 422
    assert client.post("/api/auth/password-reset/confirm", json=body).status_code == 200
    assert client.post("/api/auth/password-reset/confirm", json=body).status_code == 400
    assert client.get("/api/auth/me", headers=_auth(student)).status_code == 401
    assert client.post("/api/auth/login", data={"username": "reset-student@example.com", "password": "studio-test-password"}).status_code == 401
    login = client.post("/api/auth/login", data={"username": "reset-student@example.com", "password": "new-test-password"})
    assert login.status_code == 200
    profile = client.get("/api/auth/me", headers=_auth(login.json())).json()
    assert profile["email_verified_at"] is None


def test_reset_expiry_reissue_and_inactive_accounts(studio_api, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "PUBLIC_APP_URL", "http://localhost:5174")
    client, sessions, delivery = studio_api
    student = _register(client, "reset-expiry@example.com")
    request = lambda: client.post("/api/auth/password-reset/request", json={"email": "reset-expiry@example.com"})
    assert request().status_code == 202
    old = parse_qs(urlsplit(delivery.messages[-1][1]).fragment)["token"][0]
    assert request().status_code == 202
    new = parse_qs(urlsplit(delivery.messages[-1][1]).fragment)["token"][0]
    with sessions() as db:
        row = db.query(StudentPasswordResetToken).filter_by(token_hash=hashlib.sha256(new.encode()).hexdigest()).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    for token in (old, new):
        assert client.post("/api/auth/password-reset/confirm", json={
            "token": token, "password": "new-test-password", "confirm_password": "new-test-password",
        }).status_code == 400
    with sessions() as db:
        db.get(User, student["user"]["id"]).is_active = False
        db.commit()
    before = len(delivery.messages)
    assert request().status_code == 202
    assert len(delivery.messages) == before


def test_invitation_expiry_revocation_and_email_mismatch(studio_api):
    client, TestSession, _ = studio_api
    owner = _register(client, "expiry-owner@example.com")
    invitee = _register(client, "expiry-invitee@example.com")
    mismatch = _register(client, "different-invitee@example.com")
    with TestSession() as db:
        db.query(User).filter(User.id.in_([invitee["user"]["id"], mismatch["user"]["id"]])).update(
            {User.email_verified_at: datetime.now(timezone.utc)}, synchronize_session=False
        )
        db.commit()
    project_id = _create_project(client, owner).json()["id"]

    def invite(email):
        return client.post(
            f"/api/studio/projects/{project_id}/invitations",
            json={"email": email, "permission": "viewer"},
            headers=_auth(owner),
        ).json()

    wrong_email_invite = invite("expiry-invitee@example.com")
    token = parse_qs(urlsplit(wrong_email_invite["invitation_url"]).query)["token"][0]
    assert client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(mismatch)).status_code == 400
    assert client.post(
        f"/api/studio/projects/{project_id}/invitations/{wrong_email_invite['id']}/revoke",
        headers=_auth(owner),
    ).status_code == 204
    assert client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(invitee)).status_code == 400

    expired_invite = invite("expiry-invitee@example.com")
    expired_token = parse_qs(urlsplit(expired_invite["invitation_url"]).query)["token"][0]
    with TestSession() as db:
        row = db.query(StudioProjectInvitation).filter_by(id=expired_invite["id"]).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert client.post("/api/studio/invitations/accept", json={"token": expired_token}, headers=_auth(invitee)).status_code == 400


def test_email_verification_sends_token_only_through_delivery_and_hashes_it(studio_api):
    client, TestSession, fake_delivery = studio_api
    student = _register(client, "verify-student@example.com")
    assert client.get("/api/auth/me", headers=_auth(student)).json()["email_verified_at"] is None
    response = client.post("/api/auth/email-verification/request", headers=_auth(student))
    assert response.status_code == 202, response.text
    assert "token" not in response.json()
    token = _verification_token(fake_delivery, "verify-student@example.com")
    with TestSession() as db:
        stored = db.query(StudioEmailVerificationToken).filter_by(user_id=student["user"]["id"]).one()
        assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert token not in stored.token_hash
    confirmed = client.post("/api/auth/email-verification/confirm", json={"token": token})
    assert confirmed.status_code == 200
    assert confirmed.json()["email_verified"] is True
    profile = client.get("/api/auth/me", headers=_auth(student))
    assert profile.status_code == 200
    verified_at = profile.json()["email_verified_at"]
    assert verified_at is not None
    login = client.post("/api/auth/login", data={
        "username": "verify-student@example.com", "password": "studio-test-password",
    })
    assert login.status_code == 200
    assert client.get("/api/auth/me", headers=_auth(login.json())).json()["email_verified_at"] == verified_at
    assert client.post("/api/auth/email-verification/confirm", json={"token": token}).status_code == 400


def test_email_verification_expiry_and_resend_revoke_old_token(studio_api):
    client, TestSession, fake_delivery = studio_api
    student = _register(client, "verify-expiry@example.com")
    headers = _auth(student)
    assert client.post("/api/auth/email-verification/request", headers=headers).status_code == 202
    old_token = _verification_token(fake_delivery, "verify-expiry@example.com")
    with TestSession() as db:
        old_row = db.query(StudioEmailVerificationToken).filter_by(user_id=student["user"]["id"]).one()
        old_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert client.post("/api/auth/email-verification/confirm", json={"token": old_token}).status_code == 400

    assert client.post("/api/auth/email-verification/request", headers=headers).status_code == 202
    new_token = _verification_token(fake_delivery, "verify-expiry@example.com")
    with TestSession() as db:
        rows = db.query(StudioEmailVerificationToken).filter_by(user_id=student["user"]["id"]).order_by(StudioEmailVerificationToken.id).all()
        assert rows[0].revoked_at is not None
        assert rows[1].revoked_at is None
    assert client.post("/api/auth/email-verification/confirm", json={"token": old_token}).status_code == 400
    assert client.post("/api/auth/email-verification/confirm", json={"token": new_token}).status_code == 200


def test_invitation_acceptance_is_concurrency_safe(studio_api):
    client, TestSession, _ = studio_api
    owner = _register(client, "concurrency-owner@example.com")
    invitee = _register(client, "concurrency-invitee@example.com")
    with TestSession() as db:
        db.query(User).filter(User.id == invitee["user"]["id"]).update(
            {User.email_verified_at: datetime.now(timezone.utc)}, synchronize_session=False
        )
        db.commit()
    project_id = _create_project(client, owner).json()["id"]
    invitation = client.post(
        f"/api/studio/projects/{project_id}/invitations",
        json={"email": "concurrency-invitee@example.com", "permission": "viewer"},
        headers=_auth(owner),
    ).json()
    token = parse_qs(urlsplit(invitation["invitation_url"]).query)["token"][0]

    def accept():
        return client.post("/api/studio/invitations/accept", json={"token": token}, headers=_auth(invitee)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _index: accept(), range(2)))
    assert statuses.count(200) == 1
    assert sum(code in {400, 409} for code in statuses) == 1
    with TestSession() as db:
        assert db.query(StudioProjectMember).filter_by(project_id=project_id, user_id=invitee["user"]["id"], status="active").count() == 1


def test_project_objectives_legacy_text_remains_readable(studio_api):
    client, TestSession, _ = studio_api
    owner = _register(client, "legacy-objectives@example.com")
    with TestSession() as db:
        project = StudioProject(
            owner_id=owner["user"]["id"],
            title="Old Studio row",
            category="Education",
            problem_statement="A previously stored problem statement.",
            objectives="A legacy free-form objective string.",
            proposed_solution="A previously stored solution description.",
            status="active",
        )
        db.add(project)
        db.commit()
        project_id = project.id
    response = client.get(f"/api/studio/projects/{project_id}", headers=_auth(owner))
    assert response.status_code == 200, response.text
    assert response.json()["objectives"] == "A legacy free-form objective string."



def test_invitation_creation_survives_mail_failure(studio_api, monkeypatch):
    from app.email_delivery import EmailDeliveryUnavailable, SMTPEmailDelivery

    client, sessions, _ = studio_api
    owner = _register(client, "mail-owner@example.com")
    project_id = _create_project(client, owner).json()["id"]
    calls = []

    def unavailable(self, recipient, url):
        calls.append(recipient)
        raise EmailDeliveryUnavailable("timeout")

    monkeypatch.setattr(SMTPEmailDelivery, "send_invitation", unavailable)
    response = client.post(f"/api/studio/projects/{project_id}/invitations",
                           json={"email": "mail-student@example.com", "permission": "viewer"},
                           headers=_auth(owner))
    assert response.status_code == 201
    assert not calls
    invite = response.json()
    token = parse_qs(urlsplit(invite["invitation_url"]).query)["token"][0]
    endpoint = f"/api/studio/projects/{project_id}/invitations/{invite['id']}/send"
    assert client.post(endpoint, json={"token": token}, headers=_auth(owner)).status_code == 503
    assert calls == ["mail-student@example.com"]
    with sessions() as db:
        stored = db.query(StudioProjectInvitation).filter_by(id=invite["id"]).one()
        assert stored.revoked_at is None
        assert stored.last_sent_at is None
