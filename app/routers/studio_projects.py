"""Student-owned Project Studio workspaces and copy-and-share invitations."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.email_delivery import EmailDeliveryUnavailable, SMTPEmailDelivery
from app.models import (
    StudioProject,
    StudioProjectInvitation,
    StudioProjectMember,
    User,
    UserRole,
)
from app.schemas import (
    StudioInvitationAccept,
    StudioInvitationCreate,
    StudioInvitationOut,
    StudioMemberOut,
    StudioProjectCreate,
    StudioProjectOut,
    StudioProjectUpdate,
)


router = APIRouter(prefix="/api/studio", tags=["Project Studio"])
INVITATION_TTL = timedelta(days=7)


def require_studio_student(user: User = Depends(get_current_user)) -> User:
    # require_roles deliberately aliases legacy Participant and Student roles
    # for legacy APIs. Studio projects require the migrated Student role only.
    if user.role != UserRole.STUDENT:
        raise HTTPException(status_code=403, detail="Student access is required.")
    return user


def _project_access(db: Session, project_id: int, user: User):
    project = db.query(StudioProject).filter(StudioProject.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.owner_id == user.id:
        return project, "owner"
    membership = (
        db.query(StudioProjectMember)
        .filter(
            StudioProjectMember.project_id == project_id,
            StudioProjectMember.user_id == user.id,
            StudioProjectMember.status == "active",
        )
        .first()
    )
    if membership is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project, membership.permission


def _json_store(value):
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_read(value, fallback=None):
    if value is None:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _objectives_read(value):
    parsed = _json_read(value)
    if isinstance(parsed, list):
        return parsed
    # Preserve legacy free-form objective text on read. New writes always use
    # the validated JSON-array form.
    return value


def _project_response(project: StudioProject, permission: str) -> StudioProjectOut:
    return StudioProjectOut(
        id=project.id,
        owner_id=project.owner_id,
        title=project.title,
        category=project.category,
        academic_level=project.academic_level,
        academic_period=_json_read(project.academic_period),
        domain=project.domain,
        project_type=project.project_type,
        problem_statement=project.problem_statement,
        objectives=_objectives_read(project.objectives),
        proposed_solution=project.proposed_solution,
        technical_approach=project.technical_approach,
        constraints=_json_read(project.constraints),
        evaluation_expectations=_json_read(project.evaluation_expectations),
        additional_context=_json_read(project.additional_context),
        status=project.status,
        permission=permission,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _validate_update_nulls(data: dict):
    required_non_null = {
        "title", "category", "academic_level", "domain", "project_type",
        "problem_statement", "objectives", "proposed_solution",
    }
    if any(name in data and data[name] is None for name in required_non_null):
        raise HTTPException(status_code=422, detail="Required project context fields cannot be null.")


def _apply_project_data(project: StudioProject, data: dict):
    _validate_update_nulls(data)
    json_fields = {
        "objectives", "academic_period", "constraints",
        "evaluation_expectations", "additional_context",
    }
    for field, value in data.items():
        setattr(project, field, _json_store(value) if field in json_fields else value)


def _public_app_url():
    base_url = settings.PUBLIC_APP_URL
    if not base_url and settings.ENVIRONMENT.lower() != "production":
        base_url = settings.cors_origins[0] if settings.cors_origins else None
    if not base_url:
        raise HTTPException(status_code=503, detail="Invitation links are not configured.")
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (settings.ENVIRONMENT.lower() == "production" and parsed.scheme != "https")
    ):
        raise HTTPException(status_code=503, detail="Invitation links are not configured.")
    return base_url.rstrip("/")


@router.post("/projects", response_model=StudioProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: StudioProjectCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project = StudioProject(
        owner_id=current_user.id,
        title=payload.title,
        category=payload.category,
        academic_level=payload.academic_level.value,
        academic_period=_json_store(payload.academic_period.model_dump(mode="json")) if payload.academic_period else None,
        domain=payload.domain,
        project_type=payload.project_type,
        problem_statement=payload.problem_statement,
        objectives=_json_store([item.model_dump(mode="json") for item in payload.objectives]),
        proposed_solution=payload.proposed_solution,
        technical_approach=payload.technical_approach,
        constraints=_json_store(payload.constraints),
        evaluation_expectations=_json_store(payload.evaluation_expectations),
        additional_context=_json_store(payload.additional_context),
        status="active",
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_response(project, "owner")


@router.get("/projects", response_model=list[StudioProjectOut])
def list_projects(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    rows = (
        db.query(StudioProject, StudioProjectMember.permission)
        .outerjoin(
            StudioProjectMember,
            (StudioProjectMember.project_id == StudioProject.id)
            & (StudioProjectMember.user_id == current_user.id)
            & (StudioProjectMember.status == "active"),
        )
        .filter(or_(StudioProject.owner_id == current_user.id, StudioProjectMember.id.isnot(None)))
        .order_by(StudioProject.updated_at.desc(), StudioProject.id.desc())
        .all()
    )
    return [
        _project_response(project, "owner" if project.owner_id == current_user.id else permission)
        for project, permission in rows
    ]


@router.get("/projects/{project_id}", response_model=StudioProjectOut)
def get_project(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    return _project_response(project, permission)


@router.patch("/projects/{project_id}", response_model=StudioProjectOut)
def update_project(
    project_id: int,
    payload: StudioProjectUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission not in {"owner", "editor"}:
        raise HTTPException(status_code=403, detail="Project edit permission is required.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot be edited.")
    data = payload.model_dump(exclude_unset=True, mode="json")
    if not data:
        raise HTTPException(status_code=422, detail="At least one project field must be provided.")
    _apply_project_data(project, data)
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(project)
    return _project_response(project, permission)


@router.post("/projects/{project_id}/archive", response_model=StudioProjectOut)
def archive_project(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission != "owner":
        raise HTTPException(status_code=403, detail="Only the project owner can archive it.")
    project.status = "archived"
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(project)
    return _project_response(project, "owner")


@router.get("/projects/{project_id}/members", response_model=list[StudioMemberOut])
def list_members(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    rows = (
        db.query(StudioProjectMember, User)
        .join(User, User.id == StudioProjectMember.user_id)
        .filter(
            StudioProjectMember.project_id == project_id,
            StudioProjectMember.status == "active",
        )
        .order_by(StudioProjectMember.created_at, StudioProjectMember.id)
        .all()
    )
    return [
        StudioMemberOut(
            id=member.id,
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            permission=member.permission,
            status=member.status,
            created_at=member.created_at,
        )
        for member, user in rows
    ]


@router.delete("/projects/{project_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_member(
    project_id: int,
    member_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission != "owner":
        raise HTTPException(status_code=403, detail="Only the project owner can manage collaborators.")
    member = db.query(StudioProjectMember).filter(
        StudioProjectMember.id == member_id,
        StudioProjectMember.project_id == project.id,
        StudioProjectMember.status == "active",
    ).first()
    if member is None:
        raise HTTPException(status_code=404, detail="Project member not found.")
    member.status = "revoked"
    member.updated_at = datetime.now(timezone.utc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/projects/{project_id}/invitations",
    response_model=StudioInvitationOut,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    project_id: int,
    payload: StudioInvitationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission == "viewer":
        raise HTTPException(status_code=403, detail="Project invitation permission is required.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot receive invitations.")
    if permission == "editor" and payload.permission != "viewer":
        raise HTTPException(status_code=403, detail="Editors may invite Viewers only.")
    invited_email = str(payload.email).strip().lower()
    if invited_email == current_user.email.lower() or invited_email == project.owner.email.lower():
        raise HTTPException(status_code=409, detail="The project owner is already a project member.")
    existing_user = db.query(User).filter(func.lower(User.email) == invited_email).first()
    if existing_user and db.query(StudioProjectMember.id).filter(
        StudioProjectMember.project_id == project.id,
        StudioProjectMember.user_id == existing_user.id,
        StudioProjectMember.status == "active",
    ).first():
        raise HTTPException(status_code=409, detail="This student already has project access.")

    base_url = _public_app_url()
    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    db.query(StudioProjectInvitation).filter(
        StudioProjectInvitation.project_id == project.id,
        func.lower(StudioProjectInvitation.invited_email) == invited_email,
        StudioProjectInvitation.accepted_at.is_(None),
        StudioProjectInvitation.revoked_at.is_(None),
    ).update({StudioProjectInvitation.revoked_at: now}, synchronize_session=False)
    invitation = StudioProjectInvitation(
        project_id=project.id,
        invited_email=invited_email,
        permission=payload.permission,
        invited_by_id=current_user.id,
        token_hash=token_hash,
        expires_at=now + INVITATION_TTL,
        created_at=now,
        last_sent_at=None,
    )
    db.add(invitation)
    db.commit()
    db.refresh(invitation)
    invitation_url = f"{base_url}/studio/invitations/accept?token={quote(raw_token)}"
    return StudioInvitationOut(
        id=invitation.id,
        project_id=invitation.project_id,
        email=invitation.invited_email,
        permission=invitation.permission,
        expires_at=invitation.expires_at,
        invitation_url=invitation_url,
        email_sent=False,
    )


@router.post("/projects/{project_id}/invitations/{invitation_id}/send")
def send_invitation_email(
    project_id: int,
    invitation_id: int,
    payload: StudioInvitationAccept,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _, permission = _project_access(db, project_id, current_user)
    if permission not in {"owner", "editor"}:
        raise HTTPException(status_code=403, detail="Invitation permission is required.")
    invitation = db.query(StudioProjectInvitation).filter(
        StudioProjectInvitation.id == invitation_id,
        StudioProjectInvitation.project_id == project_id,
    ).first()
    now = datetime.now(timezone.utc)
    if invitation is None:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    expiry = invitation.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    digest = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    if (not secrets.compare_digest(digest, invitation.token_hash)
        or invitation.revoked_at or invitation.accepted_at or expiry <= now):
        raise HTTPException(status_code=409, detail="Invitation is no longer available.")
    if permission == "editor" and invitation.permission != "viewer":
        raise HTTPException(status_code=403, detail="Editors may invite Viewers only.")
    if invitation.last_sent_at:
        return {"email_sent": True}
    url = f"{_public_app_url()}/studio/invitations/accept?token={quote(payload.token)}"
    try:
        SMTPEmailDelivery().send_invitation(invitation.invited_email, url)
    except EmailDeliveryUnavailable:
        raise HTTPException(status_code=503, detail="Email delivery is unavailable. Share the invitation link or open a Gmail draft.") from None
    invitation.last_sent_at = datetime.now(timezone.utc)
    db.commit()
    return {"email_sent": True}


@router.post(
    "/projects/{project_id}/invitations/{invitation_id}/revoke",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_invitation(
    project_id: int,
    invitation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission != "owner":
        raise HTTPException(status_code=403, detail="Only the project owner can revoke invitations.")
    invitation = db.query(StudioProjectInvitation).filter(
        StudioProjectInvitation.id == invitation_id,
        StudioProjectInvitation.project_id == project.id,
        StudioProjectInvitation.accepted_at.is_(None),
        StudioProjectInvitation.revoked_at.is_(None),
    ).first()
    if invitation is None:
        raise HTTPException(status_code=404, detail="Pending invitation not found.")
    invitation.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/accept", response_model=StudioMemberOut)
def accept_invitation(
    payload: StudioInvitationAccept,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    now = datetime.now(timezone.utc)
    if current_user.email_verified_at is None:
        raise HTTPException(status_code=403, detail="Verify your account email before accepting invitations.")
    token_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    candidate = db.query(StudioProjectInvitation).filter(
        StudioProjectInvitation.token_hash == token_hash,
        func.lower(StudioProjectInvitation.invited_email) == current_user.email.lower(),
        StudioProjectInvitation.accepted_at.is_(None),
        StudioProjectInvitation.revoked_at.is_(None),
        StudioProjectInvitation.expires_at > now,
    ).first()
    if candidate is None:
        raise HTTPException(status_code=400, detail="Invitation is invalid, expired or issued to another email.")
    if candidate.project.status != "active":
        raise HTTPException(status_code=409, detail="Archived project invitations cannot be accepted.")

    accepted = db.query(StudioProjectInvitation).filter(
        StudioProjectInvitation.token_hash == token_hash,
        func.lower(StudioProjectInvitation.invited_email) == current_user.email.lower(),
        StudioProjectInvitation.accepted_at.is_(None),
        StudioProjectInvitation.revoked_at.is_(None),
        StudioProjectInvitation.expires_at > now,
        StudioProjectInvitation.project_id.in_(
            db.query(StudioProject.id).filter(StudioProject.status == "active")
        ),
    ).update(
        {
            StudioProjectInvitation.accepted_at: now,
            StudioProjectInvitation.accepted_user_id: current_user.id,
        },
        synchronize_session=False,
    )
    if accepted != 1:
        db.rollback()
        current_project_status = db.query(StudioProject.status).filter(
            StudioProject.id == candidate.project_id
        ).scalar()
        if current_project_status == "archived":
            raise HTTPException(status_code=409, detail="Archived project invitations cannot be accepted.")
        raise HTTPException(status_code=400, detail="Invitation is invalid, expired or issued to another email.")
    invitation = db.query(StudioProjectInvitation).filter(
        StudioProjectInvitation.token_hash == token_hash
    ).first()
    if invitation is None:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired.")
    if invitation.project.owner_id == current_user.id:
        db.rollback()
        raise HTTPException(status_code=409, detail="The project owner already has access.")

    member = db.query(StudioProjectMember).filter(
        StudioProjectMember.project_id == invitation.project_id,
        StudioProjectMember.user_id == current_user.id,
    ).with_for_update().first()
    if member is not None and member.status == "active":
        db.rollback()
        raise HTTPException(status_code=409, detail="This student already has project access.")
    if member is None:
        member = StudioProjectMember(
            project_id=invitation.project_id,
            user_id=current_user.id,
            permission=invitation.permission,
            status="active",
            invited_by_id=invitation.invited_by_id,
            created_at=now,
            updated_at=now,
        )
        db.add(member)
    else:
        member.permission = invitation.permission
        member.status = "active"
        member.invited_by_id = invitation.invited_by_id
        member.updated_at = now
    db.commit()
    db.refresh(member)
    return StudioMemberOut(
        id=member.id,
        user_id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        permission=member.permission,
        status=member.status,
        created_at=member.created_at,
    )
