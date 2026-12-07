import hashlib
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import Submission, SubmissionStatus, Team, TeamMember, User, UserRole
from app.schemas import SubmissionOut, SubmissionUpsert

router = APIRouter(prefix="/api/submissions", tags=["Mission Scrolls (Submissions)"])

UPLOAD_DIR = Path("uploads/scroll_docs")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {".pdf", ".ppt", ".pptx", ".doc", ".docx", ".md", ".txt", ".zip"}
MAX_FILE_BYTES = 15 * 1024 * 1024  # 15 MB


def _assert_team_member(db: Session, team_id: int, user_id: int) -> Team:
    team = db.query(Team).filter(Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found.")

    member = (
        db.query(TeamMember)
        .filter(TeamMember.team_id == team_id, TeamMember.user_id == user_id)
        .first()
    )
    if not member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only members of this clan/team can manage its Mission Scroll.",
        )
    return team


def _serialize_submission(sub: Submission) -> SubmissionOut:
    return SubmissionOut(
        id=sub.id,
        team_id=sub.team_id,
        team_name=sub.team.name,
        track=sub.team.track,
        kamon_symbol=sub.team.kamon_symbol,
        title=sub.title,
        tagline=sub.tagline,
        description=sub.description,
        tech_stack=sub.tech_stack,
        repo_url=sub.repo_url,
        demo_url=sub.demo_url,
        document_url=sub.document_url,
        status=sub.status,
        seal_hash=sub.seal_hash,
        submitted_at=sub.submitted_at,
        updated_at=sub.updated_at,
    )


@router.post("", response_model=SubmissionOut, status_code=status.HTTP_201_CREATED)
def create_or_update_scroll(
    payload: SubmissionUpsert,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = _assert_team_member(db, payload.team_id, current_user.id)

    sub = db.query(Submission).filter(Submission.team_id == team.id).first()
    if sub and sub.status == SubmissionStatus.SEALED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This Mission Scroll is already sealed with a Hanko stamp and cannot be edited.",
        )

    if not sub:
        sub = Submission(
            team_id=team.id,
            title=payload.title.strip(),
            tagline=payload.tagline.strip(),
            description=payload.description.strip(),
            tech_stack=payload.tech_stack.strip() if payload.tech_stack else None,
            repo_url=str(payload.repo_url),
            demo_url=str(payload.demo_url) if payload.demo_url else None,
            status=SubmissionStatus.DRAFT,
        )
        db.add(sub)
    else:
        sub.title = payload.title.strip()
        sub.tagline = payload.tagline.strip()
        sub.description = payload.description.strip()
        sub.tech_stack = payload.tech_stack.strip() if payload.tech_stack else None
        sub.repo_url = str(payload.repo_url)
        sub.demo_url = str(payload.demo_url) if payload.demo_url else None

    db.commit()
    db.refresh(sub)
    return _serialize_submission(sub)


@router.post("/{submission_id}/document", response_model=SubmissionOut)
async def upload_scroll_document(
    submission_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sub = db.query(Submission).filter(Submission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    _assert_team_member(db, sub.team_id, current_user.id)

    if sub.status == SubmissionStatus.SEALED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot attach new documents after sealing the Mission Scroll.",
        )

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}",
        )

    content = await file.read()
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File exceeds the 15 MB limit.",
        )

    safe_name = f"scroll_{sub.id}_{uuid.uuid4().hex[:8]}{ext}"
    disk_path = UPLOAD_DIR / safe_name
    disk_path.write_bytes(content)

    sub.document_url = f"/uploads/scroll_docs/{safe_name}"
    db.commit()
    db.refresh(sub)
    return _serialize_submission(sub)


@router.post("/{submission_id}/seal", response_model=SubmissionOut)
def seal_mission_scroll(
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sub = db.query(Submission).filter(Submission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    _assert_team_member(db, sub.team_id, current_user.id)

    if sub.status == SubmissionStatus.SEALED:
        return _serialize_submission(sub)

    now = datetime.now(timezone.utc)
    raw_token = f"{sub.id}:{sub.team_id}:{sub.repo_url}:{now.isoformat()}:{uuid.uuid4().hex}"
    seal_code = hashlib.sha256(raw_token.encode()).hexdigest()[:12].upper()

    sub.status = SubmissionStatus.SEALED
    sub.seal_hash = f"HANKO-{seal_code}"
    sub.submitted_at = now

    db.commit()
    db.refresh(sub)
    return _serialize_submission(sub)


@router.get("", response_model=list[SubmissionOut])
def list_scrolls(
    track: Optional[str] = Query(default=None),
    sealed_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Submission).join(Team, Submission.team_id == Team.id)

    if track:
        query = query.filter(Team.track.ilike(f"%{track.strip()}%"))

    # Participants see sealed scrolls + any scroll belonging to their own team; judges/admins see all
    if current_user.role == UserRole.PARTICIPANT:
        my_team_ids = [
            m.team_id
            for m in db.query(TeamMember).filter(TeamMember.user_id == current_user.id).all()
        ]
        query = query.filter(
            (Submission.status == SubmissionStatus.SEALED) | (Submission.team_id.in_(my_team_ids))
        )
    elif sealed_only:
        query = query.filter(Submission.status == SubmissionStatus.SEALED)

    scrolls = query.order_by(Submission.updated_at.desc()).all()
    return [_serialize_submission(s) for s in scrolls]