from datetime import datetime, timedelta, timezone
import hashlib
import logging
import secrets
from functools import lru_cache
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.auth import create_access_token, get_current_user, hash_password, verify_password
from app.database import get_db
from app.email_delivery import EmailDeliveryUnavailable, get_email_delivery
from app.models import StudioEmailVerificationToken, StudentPasswordResetToken, User, UserRole
from app.schemas import (
    EmailVerificationConfirm, EmailVerificationStatus, TokenResponse, UserOut, UserRegister,
    StudentPasswordResetRequest, StudentPasswordResetConfirm,
)
from app.rate_limiting import enforce_rate_limit, get_rate_limit_store

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
EMAIL_VERIFICATION_TTL = timedelta(hours=24)
REGISTRATION_CONFLICT = "Unable to create an account with these details."
RESET_REQUEST_MESSAGE = "If an eligible account exists, a password reset link will be sent."
logger = logging.getLogger("app.password_reset")


@lru_cache(maxsize=1)
def _dummy_password_hash():
    return hash_password(secrets.token_urlsafe(32))


def require_student_account(user: User):
    if user.role != UserRole.STUDENT:
        raise HTTPException(status_code=403, detail="Student access is required.")
    return user


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: UserRegister,
    request: Request,
    db: Session = Depends(get_db),
    rate_limit_store=Depends(get_rate_limit_store),
):
    from app.config import settings

    enforce_rate_limit(
        request,
        scope="register",
        identity=None,
        limit=settings.REGISTER_IP_LIMIT,
        store=rate_limit_store,
    )
    existing = db.query(User).filter(User.email == payload.email.lower()).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=REGISTRATION_CONFLICT,
        )

    user = User(
        full_name=payload.full_name.strip(),
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        role=UserRole.STUDENT,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        args = getattr(exc.orig, "args", ())
        if (args and args[0] in (1062, 23505)) or "unique constraint failed: users.email" in str(exc.orig).lower():
            raise HTTPException(status_code=400, detail=REGISTRATION_CONFLICT) from None
        raise
    db.refresh(user)

    token = create_access_token(user.id, user.role, user.session_version)
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenResponse)
def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
    rate_limit_store=Depends(get_rate_limit_store),
):
    email_input = form_data.username.strip().lower()
    from app.config import settings
    from app.rate_limiting import _consume

    # Consume IP and account buckets independently so changing usernames does not
    # remove the IP-level protection.
    ip = request.client.host if request.client else "unknown"
    _consume(rate_limit_store, "login:ip", ip, settings.LOGIN_IP_LIMIT) if rate_limit_store else None
    if rate_limit_store:
        _consume(rate_limit_store, "login:account", email_input, settings.LOGIN_ACCOUNT_LIMIT)
    elif settings.ENVIRONMENT.lower() == "production":
        raise HTTPException(status_code=503, detail="Request protection is unavailable.")
    user = db.query(User).filter(User.email == email_input).first()
    try:
        password_valid = verify_password(
            form_data.password, user.password_hash if user else _dummy_password_hash()
        )
    except (ValueError, TypeError):
        password_valid = False
    if (
        not user
        or not password_valid
        or not user.is_active
        or user.role == UserRole.JUDGE
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )

    token = create_access_token(user.id, user.role, user.session_version)
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


def _send_reset_email(delivery, email, link):
    try:
        delivery.send_password_reset(email, link)
    except Exception:
        logger.warning("password_reset_delivery_failed", extra={"event": "password_reset_delivery_failed"})


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(
    payload: StudentPasswordResetRequest,
    request: Request,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    rate_limit_store=Depends(get_rate_limit_store),
    delivery=Depends(get_email_delivery),
):
    from app.config import settings

    email = str(payload.email).strip().lower()
    enforce_rate_limit(request, scope="password-reset-request", identity=email, limit=3, store=rate_limit_store)
    base = settings.PUBLIC_APP_URL
    try:
        parsed = urlsplit(base or "")
        valid_base = (
            parsed.scheme in {"http", "https"} and bool(parsed.hostname)
            and parsed.username is None and parsed.password is None
            and not parsed.query and not parsed.fragment
            and (settings.ENVIRONMENT.lower() != "production" or parsed.scheme == "https")
        )
    except ValueError:
        valid_base = False
    if not valid_base:
        raise HTTPException(status_code=503, detail="Password recovery is temporarily unavailable.")
    user = db.query(User).filter(User.email == email).with_for_update().first()
    if user and user.is_active and user.role == UserRole.STUDENT:
        now = datetime.now(timezone.utc)
        db.query(StudentPasswordResetToken).filter(
            StudentPasswordResetToken.user_id == user.id,
            StudentPasswordResetToken.used_at.is_(None),
            StudentPasswordResetToken.revoked_at.is_(None),
        ).update({StudentPasswordResetToken.revoked_at: now}, synchronize_session=False)
        raw = secrets.token_urlsafe(32)
        db.add(StudentPasswordResetToken(
            user_id=user.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            created_at=now, expires_at=now + timedelta(minutes=30),
        ))
        db.commit()
        background.add_task(_send_reset_email, delivery, email, f"{base.rstrip('/')}/reset-password#token={raw}")
    else:
        db.rollback()
    return {"message": RESET_REQUEST_MESSAGE}


@router.post("/password-reset/confirm")
def confirm_password_reset(
    payload: StudentPasswordResetConfirm,
    request: Request,
    db: Session = Depends(get_db),
    rate_limit_store=Depends(get_rate_limit_store),
):
    enforce_rate_limit(request, scope="password-reset-confirm", identity=None, limit=10, store=rate_limit_store)
    digest = hashlib.sha256(payload.token.encode()).hexdigest()
    invalid = HTTPException(status_code=400, detail="This reset link is invalid or expired. Request a new link.")
    user_id = db.query(StudentPasswordResetToken.user_id).filter(
        StudentPasswordResetToken.token_hash == digest
    ).scalar()
    if user_id is None:
        raise invalid
    # Serialize requests and confirmations for the same account.
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user or not user.is_active or user.role != UserRole.STUDENT:
        raise invalid
    now = datetime.now(timezone.utc)
    updated = db.query(StudentPasswordResetToken).filter(
        StudentPasswordResetToken.token_hash == digest,
        StudentPasswordResetToken.user_id == user_id,
        StudentPasswordResetToken.used_at.is_(None),
        StudentPasswordResetToken.revoked_at.is_(None),
        StudentPasswordResetToken.expires_at > now,
    ).update({StudentPasswordResetToken.used_at: now}, synchronize_session=False)
    if updated != 1:
        db.rollback()
        raise invalid
    user.password_hash = hash_password(payload.password)
    user.session_version += 1
    db.query(StudentPasswordResetToken).filter(
        StudentPasswordResetToken.user_id == user_id,
        StudentPasswordResetToken.used_at.is_(None),
        StudentPasswordResetToken.revoked_at.is_(None),
    ).update({StudentPasswordResetToken.revoked_at: now}, synchronize_session=False)
    db.commit()
    return {"message": "Password reset successfully. Sign in with your new password."}


@router.post(
    "/email-verification/request",
    response_model=EmailVerificationStatus,
    status_code=status.HTTP_202_ACCEPTED,
)
def request_email_verification(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    rate_limit_store=Depends(get_rate_limit_store),
    delivery=Depends(get_email_delivery),
):
    from app.config import settings

    require_student_account(current_user)
    if current_user.email_verified_at is not None:
        return EmailVerificationStatus(
            message="This account's email is already verified.", email_verified=True
        )

    enforce_rate_limit(
        request,
        scope="email-verification",
        identity=str(current_user.id),
        limit=settings.LOGIN_ACCOUNT_LIMIT,
        store=rate_limit_store,
    )

    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    db.query(StudioEmailVerificationToken).filter(
        StudioEmailVerificationToken.user_id == current_user.id,
        StudioEmailVerificationToken.used_at.is_(None),
        StudioEmailVerificationToken.revoked_at.is_(None),
    ).update(
        {StudioEmailVerificationToken.revoked_at: now},
        synchronize_session=False,
    )
    db.add(
        StudioEmailVerificationToken(
            user_id=current_user.id,
            token_hash=token_hash,
            expires_at=now + EMAIL_VERIFICATION_TTL,
            created_at=now,
        )
    )
    from app.config import settings

    base_url = settings.PUBLIC_APP_URL
    if not base_url and settings.ENVIRONMENT.lower() != "production":
        base_url = settings.cors_origins[0] if settings.cors_origins else None
    if not base_url:
        db.rollback()
        raise HTTPException(status_code=503, detail="Email verification is temporarily unavailable.")
    verification_url = f"{base_url.rstrip('/')}/verify-email?token={quote(raw_token)}"
    try:
        delivery.send_verification(current_user.email, verification_url)
        db.commit()
    except EmailDeliveryUnavailable:
        db.rollback()
        raise HTTPException(status_code=503, detail="Email verification is temporarily unavailable.") from None

    return EmailVerificationStatus(
        message="If delivery is configured, a verification link has been sent.",
        email_verified=False,
    )


@router.post(
    "/email-verification/confirm",
    response_model=EmailVerificationStatus,
)
def confirm_email_verification(
    payload: EmailVerificationConfirm,
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    token_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    updated = db.query(StudioEmailVerificationToken).filter(
        StudioEmailVerificationToken.token_hash == token_hash,
        StudioEmailVerificationToken.used_at.is_(None),
        StudioEmailVerificationToken.revoked_at.is_(None),
        StudioEmailVerificationToken.expires_at > now,
    ).update({StudioEmailVerificationToken.used_at: now}, synchronize_session=False)
    if updated != 1:
        db.rollback()
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired.")

    token_record = db.query(StudioEmailVerificationToken).filter(
        StudioEmailVerificationToken.token_hash == token_hash
    ).first()
    user = db.query(User).filter(User.id == token_record.user_id).first()
    if user is None or not user.is_active or user.role != UserRole.STUDENT:
        db.rollback()
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired.")
    user.email_verified_at = now
    db.commit()
    return EmailVerificationStatus(message="Email verified.", email_verified=True)
