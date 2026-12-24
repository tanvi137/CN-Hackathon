from datetime import datetime, timedelta, timezone
from typing import Callable
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt import InvalidTokenError
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User, UserRole

# bcrypt_sha256 avoids bcrypt's 72-byte input truncation while retaining
# verification support for existing bcrypt hashes.
pwd_context = CryptContext(schemes=["bcrypt_sha256", "bcrypt"], deprecated=["bcrypt"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(user_id: int, role: UserRole, session_version: int = 0) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "role": role.value,
        "exp": expire,
    }
    if session_version:
        payload["ver"] = session_version
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired scroll seal (authentication token).",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "role"], "verify_signature": True},
        )
        if not isinstance(payload, dict) or set(payload) not in (
            {"sub", "role", "exp"}, {"sub", "role", "exp", "ver"}
        ):
            raise credentials_exception
        token_version = payload.get("ver", 0)
        if type(token_version) is not int or token_version < 0:
            raise credentials_exception
        user_id_str: str | None = payload.get("sub")
        token_role = payload.get("role")
        if not isinstance(user_id_str, str) or not user_id_str.isdecimal() or int(user_id_str) <= 0:
            raise credentials_exception
        if token_role not in {role.value for role in UserRole}:
            raise credentials_exception
        user_id = int(user_id_str)
    except (InvalidTokenError, ValueError, TypeError, AttributeError):
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        raise credentials_exception
    if user.role.value != token_role or user.session_version != token_version:
        raise credentials_exception
    return user


def require_roles(*allowed_roles: UserRole) -> Callable:
    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        # Legacy team/submission routes still declare PARTICIPANT until their
        # separate product migration. Student accounts remain authorized for
        # those same participant operations during the transition.
        compatible_roles = set(allowed_roles)
        if UserRole.PARTICIPANT in compatible_roles:
            compatible_roles.add(UserRole.STUDENT)
        if UserRole.STUDENT in compatible_roles:
            compatible_roles.add(UserRole.PARTICIPANT)
        if current_user.role not in compatible_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Required role: {[r.value for r in allowed_roles]}",
            )
        return current_user

    return role_checker
