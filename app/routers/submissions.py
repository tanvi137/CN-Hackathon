import hashlib
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import codecs
import re
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user, require_roles
from app.database import get_db
from app.models import JudgeAssignment, Submission, SubmissionStatus, Team, TeamMember, User, UserRole
from app.pagination import set_pagination_headers
from app.schemas import SubmissionOut, SubmissionUpsert
from app.rate_limiting import enforce_rate_limit, get_rate_limit_store
from app.malware import ScanState, get_scanner
from app.storage import PrivateStorage, build_storage
from app.config import settings

router = APIRouter(prefix="/api/submissions", tags=["Mission Scrolls (Submissions)"])
uploads_router = APIRouter(tags=["Submission Documents"])

UPLOAD_DIR = Path(settings.UPLOAD_STORAGE_PATH)
logger = logging.getLogger("app.uploads")


def get_document_storage() -> PrivateStorage:
    from app.config import settings

    if settings.DOCUMENT_STORAGE_DISABLED:
        raise HTTPException(status_code=503, detail="Document storage is temporarily unavailable.")
    return build_storage(local_root=UPLOAD_DIR)


def _cleanup_storage_key(storage: PrivateStorage, key: str) -> None:
    try:
        storage.delete(key)
    except Exception as exc:
        logger.warning(
            "upload_storage_cleanup_failed",
            extra={"event": "upload_storage_cleanup_failed", "exception_type": type(exc).__name__},
        )


def _record_scan_state(db: Session, submission: Submission, state: ScanState) -> None:
    submission.document_scan_status = state.value
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The document upload could not be completed.",
        ) from None


def _safe_previous_document_key(document_url: str | None) -> str | None:
    prefix = "/uploads/scroll_docs/"
    if not document_url or not document_url.startswith(prefix):
        return None
    key = document_url[len(prefix):]
    if (
        not key
        or Path(key).name != key
        or key in {".", ".."}
        or "\\" in key
    ):
        return None
    return key

ALLOWED_EXTENSIONS = {".pdf", ".ppt", ".pptx", ".doc", ".docx", ".md", ".txt", ".zip"}
MAX_FILE_BYTES = 15 * 1024 * 1024  # 15 MB
ALLOWED_MIME_TYPES = {
    ".pdf": {"application/pdf"},
    ".ppt": {"application/vnd.ms-powerpoint", "application/octet-stream"},
    ".pptx": {"application/vnd.openxmlformats-officedocument.presentationml.presentation", "application/zip", "application/octet-stream"},
    ".doc": {"application/msword", "application/octet-stream"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip", "application/octet-stream"},
    ".md": {"text/markdown", "text/plain", "application/octet-stream"},
    ".txt": {"text/plain", "application/octet-stream"},
    ".zip": {"application/zip", "application/x-zip-compressed", "application/octet-stream"},
}


def _valid_file_content(ext: str, content: bytes) -> bool:
    if not content:
        return False
    if ext == ".pdf":
        return content.startswith(b"%PDF-")
    if ext in {".ppt", ".doc"}:
        return content.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    if ext in {".pptx", ".docx", ".zip"}:
        return content.startswith(b"PK\x03\x04")
    if ext in {".md", ".txt"}:
        try:
            content.decode("utf-8")
            return b"\x00" not in content
        except UnicodeDecodeError:
            return False
    return False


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
    current_user: User = Depends(require_roles(UserRole.PARTICIPANT)),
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
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.PARTICIPANT)),
    rate_limit_store=Depends(get_rate_limit_store),
    storage: PrivateStorage = Depends(get_document_storage),
    scanner=Depends(get_scanner),
):
    from app.config import settings

    enforce_rate_limit(
        request,
        scope="upload",
        identity=str(current_user.id),
        limit=settings.UPLOAD_USER_LIMIT,
        store=rate_limit_store,
        include_ip=False,
    )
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

    mime_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if mime_type not in ALLOWED_MIME_TYPES[ext]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File type or content is invalid.")
    decoder = codecs.getincrementaldecoder("utf-8")() if ext in {".md", ".txt"} else None
    prefix = bytearray()
    total_bytes = 0
    with tempfile.NamedTemporaryFile(prefix="scroll-quarantine-", delete=False) as pending:
        temporary_path = Path(pending.name)
        try:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_FILE_BYTES:
                    raise HTTPException(status_code=400, detail="File exceeds the 15 MB limit.")
                if len(prefix) < 8:
                    prefix.extend(chunk[: 8 - len(prefix)])
                if decoder:
                    try:
                        decoded = decoder.decode(chunk)
                    except UnicodeDecodeError:
                        raise HTTPException(status_code=400, detail="File type or content is invalid.") from None
                    if "\x00" in decoded:
                        raise HTTPException(status_code=400, detail="File type or content is invalid.")
                pending.write(chunk)
            if decoder:
                try:
                    decoder.decode(b"", final=True)
                except UnicodeDecodeError:
                    raise HTTPException(status_code=400, detail="File type or content is invalid.") from None
            if total_bytes == 0 or not _valid_file_content(ext, bytes(prefix)):
                raise HTTPException(status_code=400, detail="File type or content is invalid.")
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise

    if scanner is None:
        temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail="Malware scanning is unavailable.")
    safe_name = f"scroll_{sub.id}_{uuid.uuid4().hex}{ext}"
    quarantine_key = f"quarantine/{safe_name}"
    final_key = safe_name
    previous_document_url = sub.document_url
    had_clean_document = bool(
        previous_document_url and sub.document_scan_status == ScanState.CLEAN.value
    )
    try:
        # Leave a previously clean document linked and downloadable until its
        # replacement has been scanned, promoted, and committed successfully.
        if not had_clean_document:
            _record_scan_state(db, sub, ScanState.PENDING)

        try:
            storage.put_file(quarantine_key, temporary_path)
        except Exception as exc:
            _cleanup_storage_key(storage, quarantine_key)
            if not had_clean_document:
                _record_scan_state(db, sub, ScanState.FAILED)
            logger.warning(
                "upload_quarantine_write_failed",
                extra={"event": "upload_quarantine_write_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Private document storage is temporarily unavailable.",
            ) from None

        try:
            scan_result = scanner.scan(temporary_path)
        except Exception as exc:
            _cleanup_storage_key(storage, quarantine_key)
            if not had_clean_document:
                _record_scan_state(db, sub, ScanState.FAILED)
            logger.warning(
                "malware_scan_failed",
                extra={"event": "malware_scan_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Malware scanning is temporarily unavailable.",
            ) from None

        if scan_result.state != ScanState.CLEAN:
            _cleanup_storage_key(storage, quarantine_key)
            if not had_clean_document:
                _record_scan_state(db, sub, scan_result.state)
            if scan_result.state == ScanState.INFECTED:
                raise HTTPException(status_code=400, detail="The uploaded file did not pass security scanning.")
            raise HTTPException(status_code=503, detail="Malware scanning is temporarily unavailable.")

        try:
            storage.put_file(final_key, temporary_path)
        except Exception as exc:
            _cleanup_storage_key(storage, final_key)
            _cleanup_storage_key(storage, quarantine_key)
            if not had_clean_document:
                _record_scan_state(db, sub, ScanState.FAILED)
            logger.warning(
                "upload_promotion_failed",
                extra={"event": "upload_promotion_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Private document storage is temporarily unavailable.",
            ) from None

        sub.document_url = f"/uploads/scroll_docs/{safe_name}"
        sub.document_scan_status = ScanState.CLEAN.value
        try:
            db.commit()
        except Exception:
            # The commit outcome can be ambiguous after a connection failure.
            # Keep the random final key rather than risk deleting an object that
            # the database may already reference; it remains private either way.
            db.rollback()
            _cleanup_storage_key(storage, quarantine_key)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The document upload could not be completed.",
            ) from None

        _cleanup_storage_key(storage, quarantine_key)
        previous_key = _safe_previous_document_key(previous_document_url)
        if had_clean_document and previous_key and previous_key != final_key:
            _cleanup_storage_key(storage, previous_key)
    finally:
        temporary_path.unlink(missing_ok=True)
    db.refresh(sub)
    return _serialize_submission(sub)


@uploads_router.get("/uploads/scroll_docs/{filename}")
def download_scroll_document(
    filename: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: PrivateStorage = Depends(get_document_storage),
):
    if (
        Path(filename).name != filename
        or filename in {".", ".."}
        or not re.fullmatch(r"scroll_[0-9]+_[0-9a-f]{8}(?:[0-9a-f]{24})?\.(?:pdf|ppt|pptx|doc|docx|md|txt|zip)", filename)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    document_url = f"/uploads/scroll_docs/{filename}"
    submission = (
        db.query(Submission)
        .options(joinedload(Submission.team))
        .filter(Submission.document_url == document_url)
        .first()
    )
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    if submission.document_scan_status != ScanState.CLEAN.value:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    allowed = current_user.role == UserRole.ADMIN
    if current_user.role in {UserRole.PARTICIPANT, UserRole.STUDENT}:
        member = (
            db.query(TeamMember.id)
            .filter(
                TeamMember.team_id == submission.team_id,
                TeamMember.user_id == current_user.id,
            )
            .first()
        )
        # Sealing makes a submission reviewable; it does not make private files
        # downloadable by every participant. Participants must remain members.
        allowed = bool(member)
    elif current_user.role == UserRole.JUDGE:
        assigned = (
            db.query(JudgeAssignment.id)
            .filter(
                JudgeAssignment.judge_id == current_user.id,
                JudgeAssignment.submission_id == submission.id,
            )
            .first()
        )
        allowed = bool(assigned) and submission.status == SubmissionStatus.SEALED
    if not allowed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    try:
        if not storage.exists(filename):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
        stream = storage.open_stream(filename)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(
            "document_storage_read_failed",
            extra={"event": "document_storage_read_failed", "exception_type": type(exc).__name__},
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Private document storage is temporarily unavailable.",
        ) from None

    return StreamingResponse(
        stream,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{submission_id}/seal", response_model=SubmissionOut)
def seal_mission_scroll(
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.PARTICIPANT)),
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
    response: Response,
    track: Optional[str] = Query(default=None),
    sealed_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Submission).join(Team, Submission.team_id == Team.id)

    if track:
        query = query.filter(Team.track.ilike(f"%{track.strip()}%"))

    # Participants see sealed scrolls + their own team's drafts; judges see assigned sealed scrolls.
    if current_user.role in {UserRole.PARTICIPANT, UserRole.STUDENT}:
        my_team_ids = db.query(TeamMember.team_id).filter(TeamMember.user_id == current_user.id)
        query = query.filter(
            (Submission.status == SubmissionStatus.SEALED) | (Submission.team_id.in_(my_team_ids))
        )
    elif current_user.role == UserRole.JUDGE:
        query = query.join(JudgeAssignment, JudgeAssignment.submission_id == Submission.id).filter(
            JudgeAssignment.judge_id == current_user.id,
            Submission.status == SubmissionStatus.SEALED,
        )
    elif current_user.role != UserRole.ADMIN:
        query = query.filter(Submission.status == SubmissionStatus.SEALED)
    if sealed_only:
        query = query.filter(Submission.status == SubmissionStatus.SEALED)

    total = query.count()
    scrolls = (
        query.options(joinedload(Submission.team))
        .order_by(Submission.updated_at.desc(), Submission.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [_serialize_submission(s) for s in scrolls]
