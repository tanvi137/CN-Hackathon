"""Explicit one-time rubric provisioning for a fresh production schema."""

from app.config import settings
from app.database import SessionLocal
from app.main import seed_default_rubric
from app.models import RubricCriterion


def main() -> None:
    if settings.ENVIRONMENT.lower() != "production":
        raise SystemExit("Rubric provisioning requires production configuration.")
    with SessionLocal() as db:
        count = db.query(RubricCriterion).count()
    if count:
        raise SystemExit("Rubric rows already exist; refusing to modify them.")
    seed_default_rubric()
    print("Default rubric provisioned.")


if __name__ == "__main__":
    main()
