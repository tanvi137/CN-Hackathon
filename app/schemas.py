from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, EmailStr, Field, HttpUrl
from app.models import SubmissionStatus, UserRole


class UserRegister(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = UserRole.PARTICIPANT


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    full_name: str
    email: EmailStr
    role: UserRole
    avatar_url: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut

# --- Team (Clan) Schemas ---
class TeamCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    track: str = Field(default="Open Innovation", min_length=2, max_length=80)
    kamon_symbol: str = Field(default="mitsudomoe", min_length=2, max_length=50)
    role_in_team: str = Field(default="Lead", min_length=2, max_length=80)


class TeamJoin(BaseModel):
    invite_code: str = Field(..., min_length=4, max_length=16)
    role_in_team: str = Field(default="Builder", min_length=2, max_length=80)


class TeamMemberOut(BaseModel):
    user_id: int
    full_name: str
    email: EmailStr
    role_in_team: str
    joined_at: datetime


class TeamOut(BaseModel):
    id: int
    name: str
    track: str
    kamon_symbol: str
    invite_code: str
    created_by: int
    created_at: datetime
    members: List[TeamMemberOut] = []

    class Config:
        from_attributes = True


# --- Mission Scroll (Submission) Schemas ---
class SubmissionUpsert(BaseModel):
    team_id: int
    title: str = Field(..., min_length=3, max_length=180)
    tagline: str = Field(..., min_length=5, max_length=280)
    description: str = Field(..., min_length=10)
    tech_stack: Optional[str] = Field(default=None, max_length=300)
    repo_url: HttpUrl
    demo_url: Optional[HttpUrl] = None


class SubmissionOut(BaseModel):
    id: int
    team_id: int
    team_name: str
    track: str
    kamon_symbol: str
    title: str
    tagline: str
    description: str
    tech_stack: Optional[str]
    repo_url: str
    demo_url: Optional[str]
    document_url: Optional[str]
    status: SubmissionStatus
    seal_hash: Optional[str]
    submitted_at: Optional[datetime]
    updated_at: datetime

    class Config:
        from_attributes = True