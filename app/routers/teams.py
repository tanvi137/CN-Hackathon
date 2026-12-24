import secrets
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session, selectinload

from app.auth import get_current_user, require_roles
from app.database import get_db
from app.models import Team, TeamMember, User, UserRole
from app.pagination import set_pagination_headers
from app.schemas import TeamCreate, TeamJoin, TeamMemberOut, TeamOut

router = APIRouter(prefix="/api/teams", tags=["Teams (Clans)"])


def _generate_invite_code(db: Session) -> str:
    while True:
        code = secrets.token_hex(3).upper()  # e.g. "9F4A2C"
        if not db.query(Team).filter(Team.invite_code == code).first():
            return code


def _serialize_team(team: Team) -> TeamOut:
    members_out = [
        TeamMemberOut(
            user_id=m.user.id,
            full_name=m.user.full_name,
            email=m.user.email,
            role_in_team=m.role_in_team,
            joined_at=m.joined_at,
        )
        for m in team.members
    ]
    return TeamOut(
        id=team.id,
        name=team.name,
        track=team.track,
        kamon_symbol=team.kamon_symbol,
        invite_code=team.invite_code,
        created_by=team.created_by,
        created_at=team.created_at,
        members=members_out,
    )


def _load_team_for_response(db: Session, team_id: int) -> Team:
    return (
        db.query(Team)
        .options(selectinload(Team.members).selectinload(TeamMember.user))
        .filter(Team.id == team_id)
        .one()
    )


@router.post("", response_model=TeamOut, status_code=status.HTTP_201_CREATED)
def create_team(
    payload: TeamCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.PARTICIPANT)),
):
    existing = db.query(Team).filter(Team.name.ilike(payload.name.strip())).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A clan/team with this name already exists.",
        )

    team = Team(
        name=payload.name.strip(),
        track=payload.track.strip(),
        kamon_symbol=payload.kamon_symbol.strip().lower(),
        invite_code=_generate_invite_code(db),
        created_by=current_user.id,
    )
    db.add(team)
    db.flush()

    membership = TeamMember(
        team_id=team.id,
        user_id=current_user.id,
        role_in_team=payload.role_in_team.strip(),
    )
    db.add(membership)
    db.commit()
    team = _load_team_for_response(db, team.id)
    return _serialize_team(team)


@router.post("/join", response_model=TeamOut)
def join_team(
    payload: TeamJoin,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.PARTICIPANT)),
):
    code = payload.invite_code.strip().upper()
    team = db.query(Team).filter(Team.invite_code == code).first()
    if not team:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid invite code.",
        )

    already_member = (
        db.query(TeamMember)
        .filter(TeamMember.team_id == team.id, TeamMember.user_id == current_user.id)
        .first()
    )
    if already_member:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are already a member of this team.",
        )

    membership = TeamMember(
        team_id=team.id,
        user_id=current_user.id,
        role_in_team=payload.role_in_team.strip(),
    )
    db.add(membership)
    db.commit()
    team = _load_team_for_response(db, team.id)
    return _serialize_team(team)


@router.get("/mine", response_model=list[TeamOut])
def get_my_teams(
    response: Response,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    base_query = (
        db.query(Team)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .filter(TeamMember.user_id == current_user.id)
    )
    total = base_query.count()
    teams = (
        base_query.options(selectinload(Team.members).selectinload(TeamMember.user))
        .order_by(Team.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [_serialize_team(t) for t in teams]
