from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.database import Base, SessionLocal, engine
from app.models import RubricCriterion
from app.routers import auth, teams, submissions 


def seed_default_rubric():
    db = SessionLocal()
    try:
        if db.query(RubricCriterion).count() == 0:
            default_criteria = [
                RubricCriterion(
                    name="Innovation & Originality",
                    description="Novelty of the idea and creative problem-solving.",
                    max_score=10,
                    weight=0.25,
                    display_order=1,
                ),
                RubricCriterion(
                    name="Technical Execution",
                    description="Code quality, architecture, and working implementation.",
                    max_score=10,
                    weight=0.30,
                    display_order=2,
                ),
                RubricCriterion(
                    name="Impact & Utility",
                    description="Real-world usefulness and clarity of value proposition.",
                    max_score=10,
                    weight=0.25,
                    display_order=3,
                ),
                RubricCriterion(
                    name="Craft & Presentation",
                    description="UI/UX polish, demo clarity, and supporting documentation.",
                    max_score=10,
                    weight=0.20,
                    display_order=4,
                ),
            ]
            db.add_all(default_criteria)
            db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    seed_default_rubric()
    yield


app = FastAPI(
    title="Mission 02: The Hidden Scroll API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(teams.router)
app.include_router(submissions.router)

@app.get("/api/health")
def health_check():
    return {"status": "ok", "chamber": "open"}