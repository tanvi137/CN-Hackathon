"""Read-only progress summaries for Project Studio workspaces."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.routers.studio_projects import _project_access, require_studio_student
from app.schemas import StudioProjectProgressOut
from app.studio_progress import build_project_progress


router = APIRouter(prefix="/api/studio", tags=["Project Studio Progress"])


@router.get("/projects/{project_id}/progress", response_model=StudioProjectProgressOut)
def get_project_progress(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    return build_project_progress(db, project_id)
