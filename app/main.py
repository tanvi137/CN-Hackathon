import logging
import os
import hmac
import time
import uuid
from contextlib import asynccontextmanager
import re
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Boolean, CheckConstraint, Enum, UniqueConstraint, inspect, text

from app.database import Base, SessionLocal, engine, get_db
from app.config import settings
from app.tidb_compat import INVITATION_CHECK, invitation_check_is_incompatible, validate_invitation_pair
from app.models import RubricCriterion
from app.errors import install_exception_handlers
from app.observability import configure_logging
from app.routers import assignments, auth, evaluations, leaderboard, teams, submissions, studio_projects, studio_documents, studio_evaluations, studio_recommendations, studio_tasks, studio_progress, studio_admin
from app.rate_limiting import validate_rate_limit_backend
from app.malware import validate_scanner
from app.storage import build_storage
from app.errors import http_exception_handler
from app.rate_limiting import _consume, get_rate_limit_store

configure_logging()
logger = logging.getLogger("app.lifecycle")
SCHEMA_REVISION = "0012_studio_text_objects"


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


def verify_migration_schema(bind):
    """Read-only validation for persistent databases. Never initialize them here."""
    with bind.connect() as connection:
        schema_inspector = inspect(connection)
        existing_tables = set(schema_inspector.get_table_names())
        if "alembic_version" not in existing_tables:
            raise RuntimeError("Database migration version is missing; adopt the schema before startup.")
        migration_version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        if migration_version not in {SCHEMA_REVISION, "0011_student_password_reset"}:
            raise RuntimeError("Database is not at a supported migration revision.")
        required_tables = dict(Base.metadata.tables)
        if migration_version == "0011_student_password_reset":
            required_tables.pop("studio_text_objects", None)
        missing_tables = set(required_tables).difference(existing_tables)
        missing_columns = {
            table_name: set(table.columns.keys())
            - {column["name"] for column in schema_inspector.get_columns(table_name)}
            for table_name, table in required_tables.items()
            if table_name in existing_tables
        }
        missing_columns = {
            table_name: columns for table_name, columns in missing_columns.items() if columns
        }
        if missing_tables or missing_columns:
            raise RuntimeError("Database schema is incomplete; apply reviewed migrations before startup.")
        if connection.dialect.name == "mysql":
            tidb_invitation_exception = invitation_check_is_incompatible(connection, schema_inspector)
            for name, table in required_tables.items():
                columns = {c["name"]: c["type"] for c in schema_inspector.get_columns(name)}
                for column in table.columns:
                    actual = columns[column.name]
                    expected = column.type
                    if isinstance(expected, Enum):
                        compatible = getattr(actual, "enums", None) == expected.enums
                    elif isinstance(expected, Boolean):
                        compatible = actual._type_affinity is Boolean._type_affinity or (
                            actual.__class__.__name__ == "TINYINT" and actual.display_width == 1
                        )
                    else:
                        compatible = actual._type_affinity is expected._type_affinity
                    if not compatible:
                        raise RuntimeError("Database column types are incompatible.")
                foreign_keys = {
                    (tuple(f["constrained_columns"]), f["referred_table"], tuple(f["referred_columns"])):
                    f.get("options", {}).get("ondelete", "RESTRICT")
                    for f in schema_inspector.get_foreign_keys(name)
                }
                for fk in table.foreign_key_constraints:
                    key = (tuple(e.parent.name for e in fk.elements), fk.referred_table.name,
                           tuple(e.column.name for e in fk.elements))
                    if key not in foreign_keys or (fk.ondelete and foreign_keys[key] != fk.ondelete):
                        raise RuntimeError("Database foreign keys are incompatible.")
                indexes = {
                    (tuple(i["column_names"]), bool(i.get("unique")))
                    for i in schema_inspector.get_indexes(name)
                }
                uniques = {cols for cols, unique in indexes if unique}
                uniques.update(tuple(c["column_names"]) for c in schema_inspector.get_unique_constraints(name))
                checks = {c["name"] for c in schema_inspector.get_check_constraints(name)}
                if any((tuple(c.name for c in i.columns), bool(i.unique)) not in indexes for i in table.indexes):
                    raise RuntimeError("Database indexes are incomplete.")
                for constraint in table.constraints:
                    if isinstance(constraint, UniqueConstraint) and tuple(c.name for c in constraint.columns) not in uniques:
                        raise RuntimeError("Database unique constraints are incomplete.")
                    if isinstance(constraint, CheckConstraint) and constraint.name and constraint.name not in checks:
                        if name == 'studio_project_invitations' and constraint.name == INVITATION_CHECK and tidb_invitation_exception:
                            validate_invitation_pair(connection)
                            continue
                        raise RuntimeError("Database check constraints are incomplete.")
            role = next(c["type"] for c in schema_inspector.get_columns("users") if c["name"] == "role")
            judge_fk = [
                fk for fk in schema_inspector.get_foreign_keys("judge_assignments")
                if fk["constrained_columns"] == ["judge_id"]
            ]
            if "STUDENT" not in getattr(role, "enums", ()) or not any(
                fk["referred_table"] == "users" and fk["referred_columns"] == ["id"]
                and fk.get("options", {}).get("ondelete") == "RESTRICT" for fk in judge_fk
            ):
                raise RuntimeError("Database identity schema is incompatible.")


def verify_production_schema():
    verify_migration_schema(engine)

    required_criteria = {
        "Innovation & Originality",
        "Technical Execution",
        "Impact & Utility",
        "Craft & Presentation",
    }
    with SessionLocal() as db:
        present_criteria = {
            row[0]
            for row in db.query(RubricCriterion.name)
            .filter(RubricCriterion.name.in_(required_criteria))
            .all()
        }
    if present_criteria != required_criteria:
        raise RuntimeError("Production rubric is incomplete; provision the required rubric before startup.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("application_startup_started", extra={"event": "startup_started"})
    try:
        if settings.ENVIRONMENT.lower() == "production":
            if os.environ.get("APP_PRODUCTION_LAUNCHER") != "1":
                raise RuntimeError("Production startup must use the guarded app.production launcher.")
            verify_production_schema()
            validate_rate_limit_backend()
            if not settings.DOCUMENT_STORAGE_DISABLED:
                validate_scanner()
                storage = build_storage()
                if settings.UPLOAD_STORAGE_BACKEND == "local":
                    storage.root.mkdir(parents=True, exist_ok=True)
                if not storage.ping():
                    raise RuntimeError("Configured upload storage is unavailable")
        elif settings.ENVIRONMENT.lower() in {"development", "test"}:
            if engine.dialect.name == "sqlite" and os.environ.get("SQLITE_AUTO_CREATE") == "1":
                Base.metadata.create_all(bind=engine)
                seed_default_rubric()
            else:
                verify_migration_schema(engine)
        else:
            raise RuntimeError("Unsupported application environment; refusing schema initialization.")
    except Exception as exc:
        logger.error(
            "application_startup_failed",
            extra={"event": "startup_failed", "exception_type": type(exc).__name__},
        )
        engine.dispose()
        raise
    logger.info("application_startup_completed", extra={"event": "startup_completed"})
    try:
        yield
    finally:
        logger.info("application_shutdown_started", extra={"event": "shutdown_started"})
        engine.dispose()
        logger.info("application_shutdown_completed", extra={"event": "shutdown_completed"})


app = FastAPI(
    title="Mission 02: The Hidden Scroll API",
    version="1.0.0",
    lifespan=lifespan,
)
install_exception_handlers(app)

def configure_cors(application: FastAPI, configuration):
    application.add_middleware(
        CORSMiddleware,
        allow_origins=configuration.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )


@app.middleware("http")
async def maintenance_guard(request, call_next):
    # A temporary, operator-controlled gate for cutover verification.
    token = os.environ.get("STUDIO_MAINTENANCE_TOKEN")
    if token and request.scope.get("path") not in {"/health", "/ready"}:
        supplied = request.headers.get("X-Maintenance-Token", "")
        if not hmac.compare_digest(token, supplied):
            from starlette.responses import JSONResponse
            return JSONResponse({"detail": "Scheduled maintenance."}, status_code=503)
    return await call_next(request)

configure_cors(app, settings)


@app.middleware("http")
async def security_headers(request, call_next):
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    started_at = time.perf_counter()
    early_response = None
    # Security checks must use the ASGI path that routing used. Older Starlette
    # versions reconstructed request.url from Host, allowing malformed Host
    # headers to change request.url.path while leaving the routed path unchanged.
    request_path = request.scope.get("path", "")
    if request.method == "POST" and re.fullmatch(r"/api/submissions/[0-9]+/document", request_path):
        store = get_rate_limit_store()
        try:
            if store is None:
                if settings.ENVIRONMENT.lower() == "production":
                    raise HTTPException(status_code=503, detail="Request protection is unavailable.")
            else:
                ip = request.client.host if request.client else "unknown"
                _consume(store, "upload:ip", ip, settings.UPLOAD_IP_LIMIT)
        except HTTPException as exc:
            early_response = await http_exception_handler(request, exc)
    response = early_response or await call_next(request)
    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    if settings.ENVIRONMENT.lower() == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    log_method = logger.error if response.status_code >= 500 else logger.warning if response.status_code >= 400 else logger.info
    log_method(
        "request_completed",
        extra={
            "event": "request_completed",
            "request_id": request_id,
            "method": request.method,
            "path": request_path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response

app.include_router(auth.router)
app.include_router(studio_projects.router)
app.include_router(studio_documents.router)
app.include_router(studio_evaluations.router)
app.include_router(studio_recommendations.router)
app.include_router(studio_tasks.router)
app.include_router(studio_progress.router)
app.include_router(studio_admin.router)
app.include_router(teams.router)
app.include_router(submissions.router)
app.include_router(submissions.uploads_router)
app.include_router(assignments.admin_router)
app.include_router(assignments.judge_directory_router)
app.include_router(assignments.judge_router)
app.include_router(evaluations.admin_router)
app.include_router(evaluations.judge_router)
app.include_router(leaderboard.admin_router)
app.include_router(leaderboard.public_router)

@app.get("/health")
@app.get("/api/health")
def health_check():
    return {"status": "ok", "chamber": "open"}


@app.get("/ready")
def readiness_check(db=Depends(get_db)):
    # Execute a trivial query through the request-scoped session so test and deployment
    # database configuration follows the same dependency path as normal API requests.
    db.execute(text("SELECT 1"))
    if db.get_bind().dialect.name == "mysql":
        try:
            verify_migration_schema(db.get_bind())
        except RuntimeError:
            raise HTTPException(status_code=503, detail="Database schema is unavailable.") from None
    if settings.ENVIRONMENT.lower() == "production":
        try:
            validate_rate_limit_backend()
            if not settings.DOCUMENT_STORAGE_DISABLED:
                validate_scanner()
                if not build_storage().ping():
                    raise RuntimeError("Storage unavailable")
        except Exception as exc:
            logger.warning(
                "readiness_dependency_failed",
                extra={"event": "readiness_dependency_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(status_code=503, detail="A required service is unavailable.") from None
    revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    return {"status": "ready", "studio_text_uploads": bool(settings.STUDIO_TEXT_UPLOADS_ENABLED and revision == "0012_studio_text_objects")}
