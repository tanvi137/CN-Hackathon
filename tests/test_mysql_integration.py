import os
import uuid
from io import BytesIO
from pathlib import Path
import zipfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app import models
from app.auth import create_access_token, hash_password
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import (
    CriterionScore,
    Evaluation,
    JudgeAssignment,
    LeaderboardEntry,
    LeaderboardPublication,
    RubricCriterion,
    Submission,
    SubmissionStatus,
    StudioDocumentExtraction,
    StudioCriterionEvaluation,
    StudioEvaluation,
    StudioEvaluationEvidence,
    StudioDocumentExtractionBlock,
    StudioEmailVerificationToken,
    StudioProject,
    StudioProjectDocument,
    StudioProjectInvitation,
    StudioProjectMember,
    StudioProjectMilestone,
    StudioProjectVersion,
    StudioRecommendation,
    StudioRecommendationEvidence,
    StudioImprovementTask,
    StudioImprovementTaskEvent,
    Team,
    TeamMember,
    User,
    UserRole,
)
from app.routers import submissions as submissions_router
from app.routers.submissions import get_document_storage
from app.malware import ScanResult, ScanState, get_scanner
from app.rate_limiting import get_rate_limit_store
from app.storage import LocalPrivateStorage
from app.studio_ai import StudioEvaluationContext, get_studio_ai_provider
from app.schemas import StudioProviderEvaluation


class MySQLFakeEvaluationProvider:
    provider_name = "mysql-test-adapter"
    model_name = "mysql-test-model"

    def __init__(self):
        self.contexts = []

    def evaluate(self, context: StudioEvaluationContext):
        self.contexts.append(context)
        evidence_id = (
            context.evidence_blocks[0]["block_id"]
            if context.evidence_blocks else None
        )
        criteria = []
        for criterion in context.rubric:
            criteria.append({
                "criterion_key": criterion["key"],
                "rating_status": "scored",
                "score": 3,
                "explanation": "Evaluation verified against the submitted project context.",
                "strengths": ["A supported strength."],
                "weaknesses": ["A bounded weakness."],
                "recommendations": ["Add a measurable validation step."],
                "missing_evidence": [],
                "evidence": (
                    [{"block_id": evidence_id, "relationship_type": "supports"}]
                    if evidence_id is not None else []
                ),
            })
        return StudioProviderEvaluation.model_validate({
            "overall_feedback": "MySQL integration evaluation.",
            "criteria": criteria,
        })


class CleanTestScanner:
    def scan(self, source_path):
        return ScanResult(ScanState.CLEAN)


EXPECTED_TEST_DATABASE = "hidden_scroll_test"
EXPECTED_TEST_HOST = "127.0.0.1"
EXPECTED_TEST_PORT = 3308
EXPECTED_TEST_REVISION = "0011_student_password_reset"
RUBRIC_WEIGHTS = {
    "Innovation & Originality": Decimal("0.25"),
    "Technical Execution": Decimal("0.30"),
    "Impact & Utility": Decimal("0.25"),
    "Craft & Presentation": Decimal("0.20"),
}
SCORES = [
    {"criterion_name": "Innovation & Originality", "score": "8.00"},
    {"criterion_name": "Technical Execution", "score": "9.00"},
    {"criterion_name": "Impact & Utility", "score": "7.00"},
    {"criterion_name": "Craft & Presentation", "score": "8.00"},
]


def build_test_database_url():
    configured_test_url = os.environ.get("MYSQL_TEST_DATABASE_URL")
    if not configured_test_url:
        raise RuntimeError(
            "MYSQL_TEST_DATABASE_URL is required; the integration suite will not derive test credentials from DATABASE_URL."
        )
    test_url = make_url(configured_test_url)

    if test_url.drivername != "mysql+pymysql":
        raise RuntimeError("MySQL integration tests require the mysql+pymysql driver.")
    if test_url.database != EXPECTED_TEST_DATABASE:
        raise RuntimeError(
            "MySQL integration tests refuse to run unless the parsed database name is exactly hidden_scroll_test."
        )
    if test_url.database in (None, "", "hidden_scroll"):
        raise RuntimeError("MySQL integration test database safety check failed.")
    if test_url.host != EXPECTED_TEST_HOST or test_url.port != EXPECTED_TEST_PORT:
        raise RuntimeError(
            "MySQL integration tests require the dedicated loopback test service at port 3308."
        )
    if test_url.username != "hidden_scroll_tester":
        raise RuntimeError("MySQL integration tests require the dedicated hidden_scroll_tester account.")
    configured_database = make_url(settings.DATABASE_URL).database
    if test_url.database == configured_database:
        raise RuntimeError("MySQL integration test URL must differ from the application database URL.")
    return test_url


def test_mysql_test_url_requires_explicit_dedicated_connection(monkeypatch):
    monkeypatch.delenv("MYSQL_TEST_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="MYSQL_TEST_DATABASE_URL is required"):
        build_test_database_url()


def test_mysql_test_url_accepts_only_test_database_and_dedicated_account(monkeypatch):
    monkeypatch.setenv(
        "MYSQL_TEST_DATABASE_URL",
        "mysql+pymysql://hidden_scroll_tester:fixture-only@127.0.0.1:3308/hidden_scroll_test",
    )
    test_url = build_test_database_url()
    assert test_url.database == EXPECTED_TEST_DATABASE
    assert test_url.username == "hidden_scroll_tester"

    monkeypatch.setenv(
        "MYSQL_TEST_DATABASE_URL",
        "mysql+pymysql://hidden_scroll_tester:fixture-only@127.0.0.1:3308/hidden_scroll",
    )
    with pytest.raises(RuntimeError, match="exactly hidden_scroll_test"):
        build_test_database_url()

    monkeypatch.setenv(
        "MYSQL_TEST_DATABASE_URL",
        "mysql+pymysql://other_account:fixture-only@127.0.0.1:3308/hidden_scroll_test",
    )
    with pytest.raises(RuntimeError, match="dedicated hidden_scroll_tester"):
        build_test_database_url()

    for unsafe_url in (
        "mysql+pymysql://hidden_scroll_tester:fixture-only@db.example:3308/hidden_scroll_test",
        "mysql+pymysql://hidden_scroll_tester:fixture-only@127.0.0.1:3307/hidden_scroll_test",
    ):
        monkeypatch.setenv("MYSQL_TEST_DATABASE_URL", unsafe_url)
        with pytest.raises(RuntimeError, match="loopback test service"):
            build_test_database_url()


def _foreign_key_signature(inspector, table_name):
    return {
        (
            tuple(item["constrained_columns"]),
            item["referred_table"],
            tuple(item["referred_columns"]),
        )
        for item in inspector.get_foreign_keys(table_name)
    }


def _model_foreign_key_signature(table):
    return {
        (
            tuple(element.parent.name for element in constraint.elements),
            element.column.table.name,
            tuple(element.column.name for element in constraint.elements),
        )
        for constraint in table.foreign_key_constraints
        for element in constraint.elements[:1]
    }


def _assert_existing_model_tables_match(inspector):
    existing_tables = set(inspector.get_table_names())
    unknown_tables = existing_tables.difference(Base.metadata.tables).difference({"alembic_version"})
    if unknown_tables:
        raise RuntimeError(
            "Unexpected tables already exist in hidden_scroll_test: "
            + ", ".join(sorted(unknown_tables))
        )

    for table_name in sorted(existing_tables):
        if table_name == "alembic_version":
            continue
        model_table = Base.metadata.tables[table_name]
        actual_columns = {column["name"] for column in inspector.get_columns(table_name)}
        expected_columns = set(model_table.columns.keys())
        actual_primary_key = set(
            inspector.get_pk_constraint(table_name).get("constrained_columns") or []
        )
        expected_primary_key = {column.name for column in model_table.primary_key.columns}
        actual_foreign_keys = _foreign_key_signature(inspector, table_name)
        expected_foreign_keys = _model_foreign_key_signature(model_table)
        if (
            actual_columns != expected_columns
            or actual_primary_key != expected_primary_key
            or actual_foreign_keys != expected_foreign_keys
        ):
            raise RuntimeError(
                f"Schema mismatch in hidden_scroll_test.{table_name}; refusing to create tables or run tests."
            )


def _assert_leaderboard_table_definitions(inspector):
    for table_name in ("leaderboard_publications", "leaderboard_entries"):
        if table_name not in inspector.get_table_names():
            raise AssertionError(f"Expected table {table_name} is missing after additive creation.")

        model_table = Base.metadata.tables[table_name]
        actual_columns = {column["name"] for column in inspector.get_columns(table_name)}
        assert actual_columns == set(model_table.columns.keys())
        assert set(inspector.get_pk_constraint(table_name).get("constrained_columns") or []) == {
            column.name for column in model_table.primary_key.columns
        }
        assert _foreign_key_signature(inspector, table_name) == _model_foreign_key_signature(
            model_table
        )

        expected_index_names = {index.name for index in model_table.indexes}
        actual_index_names = {index["name"] for index in inspector.get_indexes(table_name)}
        assert expected_index_names.issubset(actual_index_names)

        expected_unique_columns = {
            tuple(column.name for column in constraint.columns)
            for constraint in model_table.constraints
            if constraint.__class__.__name__ == "UniqueConstraint"
        }
        actual_unique_columns = {
            tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints(table_name)
        }
        assert expected_unique_columns.issubset(actual_unique_columns)

    assert _foreign_key_signature(inspector, "leaderboard_entries") == {
        (("publication_id",), "leaderboard_publications", ("id",))
    }
    assert not _foreign_key_signature(inspector, "leaderboard_entries") & {
        (("submission_id",), "submissions", ("id",))
    }
    assert _model_foreign_key_signature(Base.metadata.tables["leaderboard_publications"]) == set()


@pytest.fixture(scope="session")
def mysql_database():
    test_url = build_test_database_url()
    engine = create_engine(test_url, pool_pre_ping=True, pool_recycle=3600)
    try:
        with engine.connect() as connection:
            parsed_name = make_url(str(engine.url)).database
            if parsed_name != EXPECTED_TEST_DATABASE:
                raise RuntimeError("Connected MySQL engine is not bound to hidden_scroll_test.")
            connection.execute(text("SELECT 1"))
            inspector = inspect(connection)
            _assert_existing_model_tables_match(inspector)
            if "alembic_version" not in inspector.get_table_names():
                raise RuntimeError("hidden_scroll_test must be migrated before integration tests run.")
            version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
            if version != EXPECTED_TEST_REVISION:
                raise RuntimeError("hidden_scroll_test is not at the expected Alembic revision.")

        # Additive create_all only, with the exact database guard already passed.
        Base.metadata.create_all(bind=engine, checkfirst=True)
        with engine.connect() as connection:
            _assert_leaderboard_table_definitions(inspect(connection))

        test_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        inserted_criteria_ids = []
        with test_session() as db:
            present = {row.name for row in db.query(RubricCriterion).all()}
            for order, (name, weight) in enumerate(RUBRIC_WEIGHTS.items(), start=1):
                if name not in present:
                    criterion = RubricCriterion(
                        name=name,
                        description="MySQL integration test rubric criterion",
                        max_score=10,
                        weight=float(weight),
                        display_order=order,
                    )
                    db.add(criterion)
                    db.flush()
                    inserted_criteria_ids.append(criterion.id)
            db.commit()

        yield engine, test_session
    finally:
        if "test_session" in locals():
            with test_session() as db:
                for criterion_id in inserted_criteria_ids:
                    criterion = db.get(RubricCriterion, criterion_id)
                    if criterion is not None:
                        db.delete(criterion)
                db.commit()
        engine.dispose()


@pytest.fixture
def mysql_api(mysql_database, tmp_path, monkeypatch):
    engine, test_session = mysql_database
    run_prefix = f"it-{uuid.uuid4().hex[:12]}"

    def override_get_db():
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_scanner] = lambda: CleanTestScanner()
    app.dependency_overrides[get_rate_limit_store] = lambda: None
    monkeypatch.setattr(submissions_router, "UPLOAD_DIR", tmp_path)
    client = TestClient(app)
    yield client, test_session, run_prefix

    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_scanner, None)
    app.dependency_overrides.pop(get_rate_limit_store, None)
    with test_session() as db:
        publications = db.query(LeaderboardPublication).filter(
            LeaderboardPublication.track.like(f"{run_prefix}%")
        ).all()
        for publication in publications:
            db.delete(publication)
        db.commit()

        teams = db.query(Team).filter(Team.name.like(f"{run_prefix}%")).all()
        for team in teams:
            db.delete(team)
        db.commit()

        users = db.query(User).filter(User.email.like(f"{run_prefix}%")).all()
        for user in users:
            db.delete(user)
        db.commit()


@pytest.fixture
def studio_mysql_api(mysql_database, tmp_path):
    """Studio API fixture with private test-only storage and reversible overrides."""
    _, test_session = mysql_database
    run_prefix = f"studio-it-{uuid.uuid4().hex[:12]}"
    storage = LocalPrivateStorage(tmp_path / "studio-private")
    dependencies = (get_db, get_scanner, get_rate_limit_store, get_document_storage)
    missing = object()
    previous = {dependency: app.dependency_overrides.get(dependency, missing) for dependency in dependencies}

    def override_get_db():
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_scanner] = lambda: CleanTestScanner()
    app.dependency_overrides[get_rate_limit_store] = lambda: None
    app.dependency_overrides[get_document_storage] = lambda: storage
    client = TestClient(app)
    try:
        yield client, test_session, run_prefix, storage
    finally:
        for dependency, override in previous.items():
            if override is missing:
                app.dependency_overrides.pop(dependency, None)
            else:
                app.dependency_overrides[dependency] = override

        # Remove only records tied to accounts created with this fixture's unique prefix.
        with test_session() as db:
            users = db.query(User).filter(User.email.like(f"{run_prefix}%")).all()
            user_ids = [user.id for user in users]
            project_ids = [
                project_id
                for (project_id,) in db.query(StudioProject.id)
                .filter(StudioProject.owner_id.in_(user_ids))
                .all()
            ] if user_ids else []
            document_ids = [
                document_id
                for (document_id,) in db.query(StudioProjectDocument.id)
                .filter(StudioProjectDocument.project_id.in_(project_ids))
                .all()
            ] if project_ids else []
            extraction_ids = [
                extraction_id
                for (extraction_id,) in db.query(StudioDocumentExtraction.id)
                .filter(StudioDocumentExtraction.document_id.in_(document_ids))
                .all()
            ] if document_ids else []
            evaluation_ids = [
                evaluation_id
                for (evaluation_id,) in db.query(StudioEvaluation.id)
                .filter(StudioEvaluation.project_id.in_(project_ids))
                .all()
            ] if project_ids else []

            recommendation_ids = [
                recommendation_id
                for (recommendation_id,) in db.query(StudioRecommendation.id)
                .filter(StudioRecommendation.project_id.in_(project_ids))
                .all()
            ] if project_ids else []

            task_ids = [
                task_id
                for (task_id,) in db.query(StudioImprovementTask.id)
                .filter(StudioImprovementTask.project_id.in_(project_ids))
                .all()
            ] if project_ids else []

            if task_ids:
                db.query(StudioImprovementTaskEvent).filter(
                    StudioImprovementTaskEvent.task_id.in_(task_ids)
                ).delete(synchronize_session=False)
                db.query(StudioImprovementTask).filter(
                    StudioImprovementTask.id.in_(task_ids)
                ).delete(synchronize_session=False)

            if recommendation_ids:
                db.query(StudioRecommendationEvidence).filter(
                    StudioRecommendationEvidence.recommendation_id.in_(recommendation_ids)
                ).delete(synchronize_session=False)
                db.query(StudioRecommendation).filter(
                    StudioRecommendation.id.in_(recommendation_ids)
                ).delete(synchronize_session=False)

            if evaluation_ids:
                db.query(StudioEvaluationEvidence).filter(
                    StudioEvaluationEvidence.evaluation_id.in_(evaluation_ids)
                ).delete(synchronize_session=False)
                db.query(StudioCriterionEvaluation).filter(
                    StudioCriterionEvaluation.evaluation_id.in_(evaluation_ids)
                ).delete(synchronize_session=False)
                db.query(StudioEvaluation).filter(
                    StudioEvaluation.id.in_(evaluation_ids)
                ).delete(synchronize_session=False)

            if extraction_ids:
                db.query(StudioDocumentExtractionBlock).filter(
                    StudioDocumentExtractionBlock.extraction_id.in_(extraction_ids)
                ).delete(synchronize_session=False)
            if document_ids:
                db.query(StudioDocumentExtraction).filter(
                    StudioDocumentExtraction.document_id.in_(document_ids)
                ).delete(synchronize_session=False)
                db.query(StudioProjectDocument).filter(
                    StudioProjectDocument.id.in_(document_ids)
                ).delete(synchronize_session=False)
            if project_ids:
                db.query(StudioProjectInvitation).filter(
                    StudioProjectInvitation.project_id.in_(project_ids)
                ).delete(synchronize_session=False)
                db.query(StudioProjectMember).filter(
                    StudioProjectMember.project_id.in_(project_ids)
                ).delete(synchronize_session=False)
                db.query(StudioProjectMilestone).filter(
                    StudioProjectMilestone.project_id.in_(project_ids)
                ).delete(synchronize_session=False)
                db.query(StudioProjectVersion).filter(
                    StudioProjectVersion.project_id.in_(project_ids)
                ).delete(synchronize_session=False)
                db.query(StudioProject).filter(StudioProject.id.in_(project_ids)).delete(synchronize_session=False)
            if user_ids:
                db.query(StudioEmailVerificationToken).filter(
                    StudioEmailVerificationToken.user_id.in_(user_ids)
                ).delete(synchronize_session=False)
                db.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
            db.commit()


@pytest.fixture
def studio_mysql_evaluation_api(studio_mysql_api):
    client, test_session, prefix, storage = studio_mysql_api
    provider = MySQLFakeEvaluationProvider()
    missing = object()
    previous = app.dependency_overrides.get(get_studio_ai_provider, missing)
    app.dependency_overrides[get_studio_ai_provider] = lambda: (lambda: provider)
    try:
        yield client, test_session, prefix, storage, provider
    finally:
        if previous is missing:
            app.dependency_overrides.pop(get_studio_ai_provider, None)
        else:
            app.dependency_overrides[get_studio_ai_provider] = previous


def _register(client, prefix, label):
    email = f"{prefix}-{label}@example.com"
    response = client.post(
        "/api/auth/register",
        json={
            "full_name": f"{label.title()} Integration User",
            "email": email,
            "password": "mysql-integration-password",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _role_user(test_session, prefix, label, role):
    with test_session() as db:
        user = User(
            full_name=f"{label.title()} Integration User",
            email=f"{prefix}-{label}@example.com",
            password_hash=hash_password("mysql-integration-password"),
            role=role,
        )
        db.add(user)
        db.commit()
        user_id = user.id
    return {"id": user_id, "token": create_access_token(user_id, role)}


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _studio_docx_bytes():
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            '<w:r><w:t>Methods</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>MySQL extracted document text.</w:t></w:r></w:p>'
            '</w:body></w:document>',
        )
    return output.getvalue()


def _studio_pdf_bytes(text_content="MySQL PDF extraction evidence"):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
    })
    stream = DecodedStreamObject()
    stream.set_data(
        f"BT /F1 12 Tf 72 720 Td ({text_content}) Tj ET".encode() if text_content else b""
    )
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _create_studio_document(client, prefix, label, filename, content, mime):
    student = _register(client, prefix, label)
    headers = _auth(student["access_token"])
    project_response = client.post(
        "/api/studio/projects",
        headers=headers,
        json={
            "title": f"{prefix} {label} project",
            "category": "Education",
            "academic_level": "undergraduate_year_2",
            "academic_period": {"year_label": "2025-2026", "semester_or_term": "Spring"},
            "domain": "Computer science",
            "project_type": "Prototype",
            "problem_statement": "A reliable project is needed for this MySQL integration test.",
            "objectives": [{"text": "Verify document extraction", "success_criteria": ["Persist ordered blocks"]}],
            "proposed_solution": "Use a deterministic local parser.",
            "technical_approach": "Exercise the Studio API on MySQL.",
            "constraints": ["Test database only"],
            "evaluation_expectations": ["Preserve source traceability"],
            "additional_context": {"test": "mysql"},
        },
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    version_response = client.post(
        f"/api/studio/projects/{project['id']}/versions",
        headers=headers,
        json={"change_summary": "MySQL extraction test"},
    )
    assert version_response.status_code == 201, version_response.text
    version = version_response.json()
    upload = client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/documents",
        headers=headers,
        files={"file": (filename, content, mime)},
    )
    assert upload.status_code == 201, upload.text
    return student, project, version, upload.json()


def _studio_document_url(project, version, document):
    return (
        f"/api/studio/projects/{project['id']}/versions/{version['id']}"
        f"/documents/{document['id']}"
    )


def _create_sealed_submission(client, prefix, token, label, track):
    team_response = client.post(
        "/api/teams",
        headers=_auth(token),
        json={
            "name": f"{prefix} {label} Team",
            "track": track,
            "kamon_symbol": "mitsudomoe",
        },
    )
    assert team_response.status_code == 201, team_response.text
    team = team_response.json()
    submission_response = client.post(
        "/api/submissions",
        headers=_auth(token),
        json={
            "team_id": team["id"],
            "title": f"{label.title()} Scroll",
            "tagline": "A MySQL integration project",
            "description": "This submission exercises real MySQL persistence.",
            "tech_stack": "FastAPI and MySQL",
            "repo_url": "https://github.com/example/mysql-integration",
        },
    )
    assert submission_response.status_code == 201, submission_response.text
    submission = submission_response.json()
    upload_response = client.post(
        f"/api/submissions/{submission['id']}/document",
        headers=_auth(token),
        files={"file": ("integration.md", b"Temporary MySQL integration document", "text/markdown")},
    )
    assert upload_response.status_code == 200, upload_response.text
    sealed_response = client.post(
        f"/api/submissions/{submission['id']}/seal", headers=_auth(token)
    )
    assert sealed_response.status_code == 200, sealed_response.text
    return team, sealed_response.json()


def _create_assignment(client, admin_token, judge_id, submission_id):
    response = client.post(
        "/api/admin/assignments",
        headers=_auth(admin_token),
        json={"judge_id": judge_id, "submission_id": submission_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _evaluate(client, judge_token, assignment_id, scores=SCORES):
    return client.post(
        f"/api/judge/assignments/{assignment_id}/evaluate",
        headers=_auth(judge_token),
        json={"overall_feedback": "MySQL integration evaluation", "scores": scores},
    )


def test_mysql_connectivity_and_leaderboard_schema(mysql_database):
    engine, _ = mysql_database
    assert make_url(str(engine.url)).database == EXPECTED_TEST_DATABASE
    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1
        _assert_leaderboard_table_definitions(inspect(connection))


def test_mysql_auth_roles_team_submission_sealing_and_relationships(mysql_api):
    client, test_session, prefix = mysql_api
    participant = _register(client, prefix, "owner")
    teammate = _register(client, prefix, "teammate")
    login = client.post(
        "/api/auth/login",
        data={"username": participant["user"]["email"], "password": "mysql-integration-password"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    assert client.get("/api/auth/me", headers=_auth(token)).json()["id"] == participant["user"]["id"]

    team_response = client.post(
        "/api/teams",
        headers=_auth(token),
        json={"name": f"{prefix} Membership Team", "track": f"{prefix} Track"},
    )
    assert team_response.status_code == 201
    team = team_response.json()
    join_response = client.post(
        "/api/teams/join",
        headers=_auth(teammate["access_token"]),
        json={"invite_code": team["invite_code"]},
    )
    assert join_response.status_code == 200
    assert len(join_response.json()["members"]) == 2
    assert client.get("/api/teams/mine", headers=_auth(teammate["access_token"])).json()[0]["id"] == team["id"]

    created_submission = client.post(
        "/api/submissions",
        headers=_auth(token),
        json={
            "team_id": team["id"],
            "title": "Integration Scroll",
            "tagline": "A MySQL-backed submission",
            "description": "This entry verifies the submission relationship in MySQL.",
            "repo_url": "https://github.com/example/mysql-scroll",
        },
    )
    assert created_submission.status_code == 201
    listed = client.get("/api/submissions", headers=_auth(token))
    assert any(item["id"] == created_submission.json()["id"] for item in listed.json())
    sealed = client.post(
        f"/api/submissions/{created_submission.json()['id']}/seal", headers=_auth(token)
    )
    assert sealed.status_code == 200
    assert sealed.json()["status"] == "sealed"

    with test_session() as db:
        stored_team = db.get(Team, team["id"])
        assert stored_team.created_by == participant["user"]["id"]
        assert {member.user_id for member in stored_team.members} == {
            participant["user"]["id"],
            teammate["user"]["id"],
        }
        stored_submission = db.get(Submission, created_submission.json()["id"])
        assert stored_submission.team.id == team["id"]
        assert stored_submission.status == SubmissionStatus.SEALED
        assert stored_submission.seal_hash == sealed.json()["seal_hash"]


def test_mysql_assignment_evaluation_rubric_weight_duplicate_and_authorization(mysql_api):
    client, test_session, prefix = mysql_api
    admin = _role_user(test_session, prefix, "admin", UserRole.ADMIN)
    judge = _role_user(test_session, prefix, "judge", UserRole.JUDGE)
    other_judge = _role_user(test_session, prefix, "other-judge", UserRole.JUDGE)
    participant = _register(client, prefix, "participant")
    _, submission = _create_sealed_submission(
        client, prefix, participant["access_token"], "evaluation", f"{prefix} Review Track"
    )
    assignment = _create_assignment(
        client, admin["token"], judge["id"], submission["id"]
    )

    assert client.get(
        "/api/admin/leaderboard/preview", headers=_auth(participant["access_token"])
    ).status_code == 403
    assert client.get(
        f"/api/judge/assignments/{assignment['id']}", headers=_auth(other_judge["token"])
    ).status_code == 404
    assert _evaluate(client, other_judge["token"], assignment["id"]).status_code == 404

    missing_criterion = _evaluate(client, judge["token"], assignment["id"], SCORES[:3])
    assert missing_criterion.status_code == 422
    invalid_rubric = [dict(item) for item in SCORES]
    invalid_rubric[0]["criterion_name"] = "Not a rubric criterion"
    assert _evaluate(client, judge["token"], assignment["id"], invalid_rubric).status_code == 422

    evaluation = _evaluate(client, judge["token"], assignment["id"])
    assert evaluation.status_code == 201, evaluation.text
    assert evaluation.json()["weighted_score"] == 8.05
    assert len(evaluation.json()["scores"]) == 4
    assert _evaluate(client, judge["token"], assignment["id"]).status_code == 409
    assert client.get(
        f"/api/judge/assignments/{assignment['id']}/evaluation",
        headers=_auth(judge["token"]),
    ).status_code == 200

    with test_session() as db:
        stored_assignment = db.get(JudgeAssignment, assignment["id"])
        stored_evaluation = db.query(Evaluation).filter_by(assignment_id=assignment["id"]).one()
        assert stored_assignment.evaluation.id == stored_evaluation.id
        assert stored_evaluation.total_weighted_score == Decimal("8.05")
        assert len(stored_evaluation.scores) == 4
        assert stored_evaluation.assignment.submission.id == submission["id"]
        assert stored_evaluation.assignment.judge.id == judge["id"]


def test_mysql_concurrent_assignments_cannot_exceed_three_judges(mysql_api):
    client, test_session, prefix = mysql_api
    admin = _role_user(test_session, prefix, "concurrent-admin", UserRole.ADMIN)
    judges = [
        _role_user(test_session, prefix, f"concurrent-judge-{index}", UserRole.JUDGE)
        for index in range(1, 6)
    ]
    participant = _register(client, prefix, "concurrent-participant")
    _, submission = _create_sealed_submission(
        client, prefix, participant["access_token"], "concurrent", f"{prefix} Concurrent Track"
    )

    for judge in judges[:2]:
        _create_assignment(client, admin["token"], judge["id"], submission["id"])

    # Fill the third slot before racing two additional distinct judges for
    # assignments four and five.
    _create_assignment(client, admin["token"], judges[2]["id"], submission["id"])

    def assign(judge):
        return client.post(
            "/api/admin/assignments",
            headers=_auth(admin["token"]),
            json={"judge_id": judge["id"], "submission_id": submission["id"]},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(assign, judges[3:]))

    assert [response.status_code for response in responses] == [409, 409]
    with test_session() as db:
        assignments = db.query(JudgeAssignment).filter_by(submission_id=submission["id"]).all()
        assert len(assignments) == 3
        assert len({item.judge_id for item in assignments}) == 3


def test_mysql_leaderboard_publication_unpublishing_and_history(mysql_api):
    client, test_session, prefix = mysql_api
    admin = _role_user(test_session, prefix, "leaderboard-admin", UserRole.ADMIN)
    judge = _role_user(test_session, prefix, "leaderboard-judge", UserRole.JUDGE)
    participant = _register(client, prefix, "leaderboard-participant")
    track = f"{prefix} Public Track"
    _, submission = _create_sealed_submission(
        client, prefix, participant["access_token"], "leaderboard", track
    )
    assignment = _create_assignment(client, admin["token"], judge["id"], submission["id"])
    evaluation = _evaluate(client, judge["token"], assignment["id"])
    assert evaluation.status_code == 201

    preview = client.get(
        f"/api/admin/leaderboard/preview?track={track.replace(' ', '%20')}",
        headers=_auth(admin["token"]),
    )
    assert preview.status_code == 200
    assert preview.json() == []
    assert client.get("/api/leaderboard").json() == {"published": False, "results": []}

    second_judge = _role_user(test_session, prefix, "second-judge", UserRole.JUDGE)
    second_assignment = _create_assignment(
        client, admin["token"], second_judge["id"], submission["id"]
    )
    assert _evaluate(client, second_judge["token"], second_assignment["id"]).status_code == 201
    two_reviews = client.get(
        f"/api/admin/leaderboard/preview?track={track.replace(' ', '%20')}",
        headers=_auth(admin["token"]),
    )
    assert two_reviews.json() == []

    third_judge = _role_user(test_session, prefix, "third-judge", UserRole.JUDGE)
    third_assignment = _create_assignment(
        client, admin["token"], third_judge["id"], submission["id"]
    )
    updated_scores = [dict(item) for item in SCORES]
    for item in updated_scores:
        item["score"] = "10.00"
    assert _evaluate(client, third_judge["token"], third_assignment["id"], updated_scores).status_code == 201

    qualified_preview = client.get(
        f"/api/admin/leaderboard/preview?track={track.replace(' ', '%20')}",
        headers=_auth(admin["token"]),
    )
    assert qualified_preview.status_code == 200
    assert qualified_preview.json()[0]["weighted_score"] == 8.70

    published = client.post("/api/admin/leaderboard/publish", headers=_auth(admin["token"]))
    assert published.status_code == 200
    public_track_url = f"/api/leaderboard?track={track.replace(' ', '%20')}"
    first_public = client.get(public_track_url)
    assert first_public.status_code == 200
    assert first_public.json()["published"] is True
    assert first_public.json()["results"][0]["weighted_score"] == 8.70

    new_preview = client.get(
        f"/api/admin/leaderboard/preview?track={track.replace(' ', '%20')}",
        headers=_auth(admin["token"]),
    )
    assert new_preview.json()[0]["weighted_score"] == 8.70
    assert client.get(public_track_url).json()["results"][0]["weighted_score"] == 8.70

    republished = client.post(
        f"/api/admin/leaderboard/publish?track={track.replace(' ', '%20')}",
        headers=_auth(admin["token"]),
    )
    assert republished.status_code == 200
    assert republished.json()["publication_ids"] != published.json()["publication_ids"]
    assert client.get(public_track_url).json()["results"][0]["weighted_score"] == 8.70


def test_mysql_failed_foreign_key_transaction_rolls_back(mysql_database):
    _, test_session = mysql_database
    with test_session() as db:
        criterion = db.query(RubricCriterion).first()
        before = db.query(CriterionScore).count()
        db.add(CriterionScore(evaluation_id=2147483000, criterion_id=criterion.id, score=5.0))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert db.query(CriterionScore).count() == before


def test_mysql_nullable_evaluated_at_serializes_for_admin_and_assigned_judge(mysql_api):
    client, test_session, prefix = mysql_api
    admin = _role_user(test_session, prefix, "nullable-admin", UserRole.ADMIN)
    judge = _role_user(test_session, prefix, "nullable-judge", UserRole.JUDGE)
    participant = _register(client, prefix, "nullable-participant")
    _, submission = _create_sealed_submission(
        client, prefix, participant["access_token"], "nullable", f"{prefix} Nullable Track"
    )
    assignment = _create_assignment(client, admin["token"], judge["id"], submission["id"])
    assert _evaluate(client, judge["token"], assignment["id"]).status_code == 201

    with test_session() as db:
        evaluation = db.query(Evaluation).filter_by(assignment_id=assignment["id"]).one()
        evaluation.evaluated_at = None
        db.commit()
        evaluation_id = evaluation.id

    admin_response = client.get("/api/admin/evaluations", headers=_auth(admin["token"]))
    judge_response = client.get(
        f"/api/judge/assignments/{assignment['id']}/evaluation",
        headers=_auth(judge["token"]),
    )

    assert admin_response.status_code == 200
    item = next(row for row in admin_response.json() if row["id"] == evaluation_id)
    assert item["evaluated_at"] is None
    assert judge_response.status_code == 200
    assert judge_response.json()["evaluated_at"] is None
    with test_session() as db:
        assert db.get(Evaluation, evaluation_id).evaluated_at is None


def test_mysql_decimal_rounding_precision_and_timestamp_serialization(mysql_api):
    client, test_session, prefix = mysql_api
    admin = _role_user(test_session, prefix, "precision-admin", UserRole.ADMIN)
    judge = _role_user(test_session, prefix, "precision-judge", UserRole.JUDGE)
    participant = _register(client, prefix, "precision-participant")
    _, submission = _create_sealed_submission(
        client, prefix, participant["access_token"], "precision", f"{prefix} Precision Track"
    )
    assignment = _create_assignment(client, admin["token"], judge["id"], submission["id"])
    edge_scores = [
        {"criterion_name": "Innovation & Originality", "score": "0.02"},
        {"criterion_name": "Technical Execution", "score": "0.00"},
        {"criterion_name": "Impact & Utility", "score": "0.00"},
        {"criterion_name": "Craft & Presentation", "score": "0.00"},
    ]
    invalid_scores = [dict(item) for item in edge_scores]
    invalid_scores[0]["score"] = "0.001"
    assert _evaluate(client, judge["token"], assignment["id"], invalid_scores).status_code == 422

    response = _evaluate(client, judge["token"], assignment["id"], edge_scores)
    assert response.status_code == 201, response.text
    assert response.json()["weighted_score"] == 0.01
    assert response.json()["scores"][0]["score"] == 0.02
    assert datetime.fromisoformat(response.json()["evaluated_at"]).tzinfo is not None
    assert response.json()["evaluated_at"].endswith("Z")


def test_mysql_failed_evaluation_and_publish_roll_back_atomically(mysql_api):
    client, test_session, prefix = mysql_api
    admin = _role_user(test_session, prefix, "rollback-admin", UserRole.ADMIN)
    judge = _role_user(test_session, prefix, "rollback-judge", UserRole.JUDGE)
    participant = _register(client, prefix, "rollback-participant")
    track = f"{prefix} Rollback Track"
    _, submission = _create_sealed_submission(
        client, prefix, participant["access_token"], "rollback", track
    )
    assignment = _create_assignment(client, admin["token"], judge["id"], submission["id"])
    non_raising_client = TestClient(app, raise_server_exceptions=False)

    def violate_score_fk(_mapper, _connection, target):
        target.criterion_id = 2147483000

    event.listen(CriterionScore, "before_insert", violate_score_fk)
    try:
        failed_evaluation = non_raising_client.post(
            f"/api/judge/assignments/{assignment['id']}/evaluate",
            headers=_auth(judge["token"]),
            json={"overall_feedback": "This transaction must roll back", "scores": SCORES},
        )
    finally:
        event.remove(CriterionScore, "before_insert", violate_score_fk)
    assert failed_evaluation.status_code == 500
    with test_session() as db:
        stored_assignment = db.get(JudgeAssignment, assignment["id"])
        assert stored_assignment.evaluation is None
        assert stored_assignment.status.value == "pending"
        assert db.query(Evaluation).filter_by(assignment_id=assignment["id"]).count() == 0
        assert db.query(CriterionScore).count() == 0

    successful = _evaluate(client, judge["token"], assignment["id"])
    assert successful.status_code == 201

    second_judge = _role_user(test_session, prefix, "rollback-second-judge", UserRole.JUDGE)
    second_assignment = _create_assignment(
        client, admin["token"], second_judge["id"], submission["id"]
    )
    assert _evaluate(client, second_judge["token"], second_assignment["id"]).status_code == 201

    third_judge = _role_user(test_session, prefix, "rollback-third-judge", UserRole.JUDGE)
    third_assignment = _create_assignment(
        client, admin["token"], third_judge["id"], submission["id"]
    )
    assert _evaluate(client, third_judge["token"], third_assignment["id"]).status_code == 201

    first_publish = client.post("/api/admin/leaderboard/publish", headers=_auth(admin["token"]))
    assert first_publish.status_code == 200

    def violate_snapshot_fk(_mapper, _connection, target):
        target.publication_id = 2147483000

    event.listen(LeaderboardEntry, "before_insert", violate_snapshot_fk)
    try:
        failed_publish = non_raising_client.post(
            f"/api/admin/leaderboard/publish?track={track.replace(' ', '%20')}",
            headers=_auth(admin["token"]),
        )
    finally:
        event.remove(LeaderboardEntry, "before_insert", violate_snapshot_fk)
    assert failed_publish.status_code == 500
    with test_session() as db:
        publications = db.query(LeaderboardPublication).filter_by(track=track).all()
        assert len(publications) == 1
        assert publications[0].is_published is True
        assert publications[0].unpublished_at is None
        assert len(publications[0].entries) == 1


@pytest.mark.parametrize(
    ("filename", "content", "mime", "expected_type"),
    [
        ("evidence.md", b"# Methods\n\nText with [reference](https://example.test).\n\n- one\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```py\nprint(1)\n```\n\n> quote\n", "text/markdown", "heading"),
        ("evidence.txt", b"First paragraph.\n\nSecond paragraph.", "text/plain", "paragraph"),
        ("evidence.docx", _studio_docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "heading"),
        ("evidence.pdf", _studio_pdf_bytes(), "application/pdf", "page"),
    ],
)
def test_mysql_studio_upload_extracts_all_formats_with_order_and_traceability(
    studio_mysql_api, filename, content, mime, expected_type
):
    client, test_session, prefix, _ = studio_mysql_api
    student, project, version, document = _create_studio_document(
        client, prefix, Path(filename).stem, filename, content, mime
    )
    headers = _auth(student["access_token"])
    url = _studio_document_url(project, version, document)
    extraction_response = client.post(f"{url}/extract", headers=headers)
    assert extraction_response.status_code == 200, extraction_response.text
    result = extraction_response.json()
    assert result["status"] == "succeeded"
    assert (result["document_id"], result["project_id"], result["version_id"]) == (
        document["id"], project["id"], version["id"]
    )
    blocks = result["blocks"]
    assert blocks
    assert blocks[0]["block_type"] == expected_type
    assert [block["block_order"] for block in blocks] == list(range(len(blocks)))
    assert all(
        (block["document_id"], block["project_id"], block["version_id"])
        == (document["id"], project["id"], version["id"])
        for block in blocks
    )
    fetched = client.get(f"{url}/extraction", headers=headers)
    repeated = client.post(f"{url}/extract", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == result["id"]
    assert repeated.json()["id"] == result["id"]
    with test_session() as db:
        stored_run = db.get(StudioDocumentExtraction, result["id"])
        stored_blocks = (
            db.query(StudioDocumentExtractionBlock)
            .filter_by(extraction_id=result["id"])
            .order_by(StudioDocumentExtractionBlock.block_order)
            .all()
        )
        assert stored_run.document_id == document["id"]
        assert [block.block_order for block in stored_blocks] == list(range(len(blocks)))


def test_mysql_studio_markdown_blocks_preserve_supported_structure(studio_mysql_api):
    client, _, prefix, _ = studio_mysql_api
    markdown = (
        "# Methods\n\nA paragraph with [guide](https://example.test/guide).\n\n"
        "1. First\n2. Second\n\n- Alpha\n- Beta\n\n"
        "| Input | Output |\n|---|---|\n| source | result |\n\n"
        "```python\nprint('safe text')\n```\n\n> Quoted material\n"
    )
    student, project, version, document = _create_studio_document(
        client, prefix, "markdown", "structure.md", markdown.encode(), "text/markdown"
    )
    url = _studio_document_url(project, version, document)
    result = client.post(f"{url}/extract", headers=_auth(student["access_token"])).json()
    assert result["status"] == "succeeded"
    blocks = result["blocks"]
    kinds = {block["block_type"] for block in blocks}
    assert {"heading", "paragraph", "ordered_list", "unordered_list", "table", "code", "blockquote", "link"}.issubset(kinds)
    heading = next(block for block in blocks if block["block_type"] == "heading")
    assert heading["text"] == "Methods"
    assert heading["structured_content"]["level"] == 1
    assert heading["source_start"] == 0
    assert heading["source_end"] > heading["source_start"]
    assert any(block["section_reference"] == "Methods" for block in blocks if block["block_type"] == "paragraph")
    table = next(block for block in blocks if block["block_type"] == "table")
    assert table["structured_content"]["rows"][1] == ["source", "result"]
    code = next(block for block in blocks if block["block_type"] == "code")
    assert code["structured_content"]["language"] == "python"
    link = next(block for block in blocks if block["block_type"] == "link")
    assert link["structured_content"]["url"] == "https://example.test/guide"


def test_mysql_studio_extraction_access_and_version_isolation(studio_mysql_api):
    client, _, prefix, _ = studio_mysql_api
    student, project, version, document = _create_studio_document(
        client, prefix, "owner", "private.txt", b"Private evidence", "text/plain"
    )
    outsider = _register(client, prefix, "outsider")
    headers = _auth(student["access_token"])
    url = _studio_document_url(project, version, document)
    assert client.post(f"{url}/extract", headers=_auth(outsider["access_token"])).status_code == 404
    assert client.get(f"{url}/extraction", headers=_auth(outsider["access_token"])).status_code == 404
    assert client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/finalize", headers=headers
    ).status_code == 200
    other_version_response = client.post(
        f"/api/studio/projects/{project['id']}/versions",
        headers=headers,
        json={"change_summary": "Second version"},
    )
    assert other_version_response.status_code == 201, other_version_response.text
    other_version = other_version_response.json()
    wrong_version_url = _studio_document_url(project, other_version, document)
    assert client.post(f"{wrong_version_url}/extract", headers=headers).status_code == 404
    assert client.get(f"{wrong_version_url}/extraction", headers=headers).status_code == 404


def test_mysql_studio_extraction_reports_tampering_and_textless_pdf(studio_mysql_api):
    client, test_session, prefix, storage = studio_mysql_api
    student, project, version, document = _create_studio_document(
        client, prefix, "tampered", "tampered.txt", b"Original bytes", "text/plain"
    )
    with test_session() as db:
        stored = db.get(StudioProjectDocument, document["id"])
        storage._path(stored.storage_key).write_bytes(b"Changed bytes")
    headers = _auth(student["access_token"])
    url = _studio_document_url(project, version, document)
    failed = client.post(f"{url}/extract", headers=headers)
    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    assert failed.json()["error_code"] == "document_parse_failed"

    assert client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/finalize", headers=headers
    ).status_code == 200
    blank_version_response = client.post(
        f"/api/studio/projects/{project['id']}/versions",
        headers=headers,
        json={"change_summary": "Scanned PDF fixture"},
    )
    assert blank_version_response.status_code == 201, blank_version_response.text
    blank_version = blank_version_response.json()
    blank_upload = client.post(
        f"/api/studio/projects/{project['id']}/versions/{blank_version['id']}/documents",
        headers=headers,
        files={"file": ("blank.pdf", _studio_pdf_bytes(text_content=""), "application/pdf")},
    )
    assert blank_upload.status_code == 201, blank_upload.text
    blank_document = blank_upload.json()
    blank_url = _studio_document_url(project, blank_version, blank_document)
    no_text = client.post(f"{blank_url}/extract", headers=headers)
    assert no_text.status_code == 200
    assert no_text.json()["status"] == "failed"
    assert no_text.json()["error_code"] == "no_extractable_text"



def test_mysql_studio_evaluation_persists_versioned_results_and_evidence(
    studio_mysql_evaluation_api,
):
    client, test_session, prefix, _, provider = studio_mysql_evaluation_api
    student, project, version, document = _create_studio_document(
        client,
        prefix,
        "evaluation",
        "research.md",
        b"# Methodology\\n\\nThe prototype was tested with five sample inputs.",
        "text/markdown",
    )
    headers = _auth(student["access_token"])
    document_url = _studio_document_url(project, version, document)

    extraction = client.post(f"{document_url}/extract", headers=headers)
    assert extraction.status_code == 200, extraction.text
    assert extraction.json()["status"] == "succeeded"

    finalized = client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/finalize",
        headers=headers,
    )
    assert finalized.status_code == 200, finalized.text

    response = client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/evaluations",
        headers=headers,
        json={},
    )
    assert response.status_code == 201, response.text

    result = response.json()
    assert result["status"] == "succeeded"
    assert result["provider_name"] == "mysql-test-adapter"
    assert result["model_name"] == "mysql-test-model"
    assert result["is_advisory"] is True
    assert result["weighted_score"] == "3.00"
    assert provider is not None
    assert len(provider.contexts) == 1
    criterion_keys = {item["criterion_key"] for item in result["criteria"]}
    assert criterion_keys == {item["key"] for item in provider.contexts[0].rubric}
    assert len(criterion_keys) == len(result["criteria"])

    with test_session() as db:
        stored = db.get(StudioEvaluation, result["id"])
        assert stored is not None
        assert stored.project_id == project["id"]
        assert stored.project_version_id == version["id"]
        stored_criteria = (
            db.query(StudioCriterionEvaluation)
            .filter_by(evaluation_id=result["id"])
            .all()
        )
        assert len(stored_criteria) == len(result["criteria"])
        assert {row.rubric_criterion.key for row in stored_criteria} == criterion_keys
        stored_evidence = (
            db.query(StudioEvaluationEvidence)
            .filter_by(evaluation_id=result["id"])
            .all()
        )
        assert len(stored_evidence) == len(result["evidence"])
        assert stored_evidence
        assert all(
            row.project_id == project["id"] and row.project_version_id == version["id"]
            for row in stored_evidence
        )


def test_mysql_studio_recommendations_persist_history_evidence_and_authorization(
    studio_mysql_evaluation_api,
):
    client, test_session, prefix, _, provider = studio_mysql_evaluation_api
    student, project, version, document = _create_studio_document(
        client,
        prefix,
        "recommendations",
        "recommendation-evidence.md",
        b"# Method\n\nThe prototype was checked with five sample inputs.",
        "text/markdown",
    )
    owner_headers = _auth(student["access_token"])
    extraction_response = client.post(
        f"{_studio_document_url(project, version, document)}/extract", headers=owner_headers
    )
    assert extraction_response.status_code == 200, extraction_response.text
    extraction = extraction_response.json()
    assert extraction["status"] == "succeeded"
    assert client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/finalize",
        headers=owner_headers,
    ).status_code == 200

    evaluation_response = client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/evaluations",
        headers=owner_headers,
        json={},
    )
    assert evaluation_response.status_code == 201, evaluation_response.text
    evaluation = evaluation_response.json()
    assert evaluation["status"] == "succeeded"
    assert len(provider.contexts) == 1
    evaluated_criterion_keys = {item["criterion_key"] for item in evaluation["criteria"]}
    assert evaluated_criterion_keys == {item["key"] for item in provider.contexts[0].rubric}
    assert len(evaluated_criterion_keys) == len(evaluation["criteria"])
    assert evaluation["evidence"]

    recommendations_url = f"/api/studio/projects/{project['id']}/recommendations"
    generated = client.post(recommendations_url, headers=owner_headers)
    assert generated.status_code == 200, generated.text
    bundle = generated.json()
    assert bundle["evaluation_id"] == evaluation["id"]
    assert bundle["project_id"] == project["id"]
    assert bundle["project_version_id"] == version["id"]
    recommendation_criterion_keys = {item["criterion_key"] for item in bundle["recommendations"]}
    assert recommendation_criterion_keys == evaluated_criterion_keys
    assert len(bundle["recommendations"]) == len(evaluation["criteria"])
    assert all(item["evidence"] for item in bundle["recommendations"])
    assert all(item["criterion_key"] for item in bundle["recommendations"])

    with test_session() as db:
        persisted = (
            db.query(StudioRecommendation)
            .filter_by(evaluation_id=evaluation["id"])
            .order_by(StudioRecommendation.id)
            .all()
        )
        assert len(persisted) == len(bundle["recommendations"])
        for recommendation in persisted:
            assert recommendation.project_id == project["id"]
            assert recommendation.project_version_id == version["id"]
            assert recommendation.evaluation.project_id == project["id"]
            assert recommendation.evaluation.project_version_id == version["id"]
            assert recommendation.criterion_evaluation.evaluation_id == evaluation["id"]
            assert recommendation.criterion_evaluation.rubric_criterion.key == recommendation.criterion_key
            links = recommendation.evidence_references
            assert links
            for link in links:
                source = link.evaluation_evidence
                assert source.evaluation_id == evaluation["id"]
                assert source.project_id == project["id"]
                assert source.project_version_id == version["id"]
                assert source.document_id == document["id"]
                assert source.extraction_id == extraction["id"]
                assert source.block_id in {block["id"] for block in extraction["blocks"]}

    repeated = client.post(recommendations_url, headers=owner_headers)
    assert repeated.status_code == 200, repeated.text
    assert [item["id"] for item in repeated.json()["recommendations"]] == [
        item["id"] for item in bundle["recommendations"]
    ]

    # Create a later version and evaluation, then confirm the earlier snapshot remains readable.
    second_version_response = client.post(
        f"/api/studio/projects/{project['id']}/versions",
        headers=owner_headers,
        json={"change_summary": "Later recommendation history version"},
    )
    assert second_version_response.status_code == 201, second_version_response.text
    second_version = second_version_response.json()
    second_upload = client.post(
        f"/api/studio/projects/{project['id']}/versions/{second_version['id']}/documents",
        headers=owner_headers,
        files={"file": ("new-evidence.txt", b"A later test used eight sample inputs.", "text/plain")},
    )
    assert second_upload.status_code == 201, second_upload.text
    second_document = second_upload.json()
    assert client.post(
        f"{_studio_document_url(project, second_version, second_document)}/extract", headers=owner_headers
    ).status_code == 200
    assert client.post(
        f"/api/studio/projects/{project['id']}/versions/{second_version['id']}/finalize",
        headers=owner_headers,
    ).status_code == 200
    second_evaluation_response = client.post(
        f"/api/studio/projects/{project['id']}/versions/{second_version['id']}/evaluations",
        headers=owner_headers,
        json={},
    )
    assert second_evaluation_response.status_code == 201, second_evaluation_response.text
    second_evaluation = second_evaluation_response.json()
    second_recommendations = client.post(recommendations_url, headers=owner_headers)
    assert second_recommendations.status_code == 200, second_recommendations.text
    assert second_recommendations.json()["evaluation_id"] == second_evaluation["id"]

    historical = client.get(
        recommendations_url, headers=owner_headers, params={"evaluation_id": evaluation["id"]}
    )
    assert historical.status_code == 200, historical.text
    assert historical.json()["project_version_id"] == version["id"]
    assert [item["id"] for item in historical.json()["recommendations"]] == [
        item["id"] for item in bundle["recommendations"]
    ]

    viewer = _register(client, prefix, "recommendation-viewer")
    with test_session() as db:
        db.add(StudioProjectMember(
            project_id=project["id"],
            user_id=viewer["user"]["id"],
            permission="viewer",
            status="active",
            invited_by_id=student["user"]["id"],
        ))
        db.commit()
    assert client.get(
        recommendations_url, headers=_auth(viewer["access_token"]), params={"evaluation_id": evaluation["id"]}
    ).status_code == 200
    assert client.post(recommendations_url, headers=_auth(viewer["access_token"])).status_code == 403

    outsider = _register(client, prefix, "recommendation-outsider")
    assert client.get(
        recommendations_url, headers=_auth(outsider["access_token"]), params={"evaluation_id": evaluation["id"]}
    ).status_code == 404


def test_mysql_studio_improvement_tasks_persist_history_and_enforce_project_access(
    studio_mysql_evaluation_api,
):
    client, test_session, prefix, _, _ = studio_mysql_evaluation_api
    student, project, version, document = _create_studio_document(
        client,
        prefix,
        "tasks",
        "task-evidence.txt",
        b"The prototype was checked with five input samples.",
        "text/plain",
    )
    owner_headers = _auth(student["access_token"])
    document_url = _studio_document_url(project, version, document)
    extracted = client.post(f"{document_url}/extract", headers=owner_headers)
    assert extracted.status_code == 200, extracted.text
    assert extracted.json()["status"] == "succeeded"
    assert client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/finalize",
        headers=owner_headers,
    ).status_code == 200
    evaluation = client.post(
        f"/api/studio/projects/{project['id']}/versions/{version['id']}/evaluations",
        headers=owner_headers,
        json={},
    )
    assert evaluation.status_code == 201, evaluation.text
    evaluation_payload = evaluation.json()
    evaluation_id = evaluation_payload["id"]
    recommendations_url = f"/api/studio/projects/{project['id']}/recommendations"
    generated = client.post(recommendations_url, headers=owner_headers)
    assert generated.status_code == 200, generated.text
    recommendations_payload = generated.json()
    recommendations = recommendations_payload["recommendations"]
    assert recommendations
    assert {item["criterion_key"] for item in recommendations} == {
        item["criterion_key"] for item in evaluation_payload["criteria"]
    }
    recommendation = recommendations[0]

    task_creation_url = f"/api/studio/projects/{project['id']}/recommendations/{recommendation['id']}/tasks"
    barrier = Barrier(3)

    def create_linked_task(_):
        barrier.wait()
        return client.post(task_creation_url, headers=owner_headers, json={})

    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(create_linked_task, range(3)))
    assert all(response.status_code == 201 for response in responses)
    assert len({response.json()["id"] for response in responses}) == 1
    from_recommendation = responses[0]
    assert from_recommendation.status_code == 201, from_recommendation.text
    task = from_recommendation.json()
    assert task["project_id"] == project["id"]
    assert task["recommendation_id"] == recommendation["id"]
    assert task["evaluation_id"] == evaluation_id
    assert task["criterion_evaluation_id"] == recommendation["criterion_evaluation_id"]
    assert task["status"] == "pending"
    assert task["completed_at"] is None
    assert task["history"][0]["event_type"] == "created"

    manual = client.post(
        f"/api/studio/projects/{project['id']}/tasks",
        headers=owner_headers,
        json={"title": "Review the test notes", "description": "Summarize the observed input cases."},
    )
    assert manual.status_code == 201, manual.text
    assert manual.json()["recommendation_id"] is None

    task_url = f"/api/studio/projects/{project['id']}/tasks/{task['id']}"
    completed = client.patch(task_url, headers=owner_headers, json={"status": "completed"})
    assert completed.status_code == 200, completed.text
    assert completed.json()["completed_at"] is not None
    assert len(completed.json()["history"]) == 2
    with test_session() as db:
        stored = db.get(StudioImprovementTask, task["id"])
        assert stored is not None
        assert stored.recommendation.project_id == project["id"]
        assert stored.evaluation.project_version_id == version["id"]
        assert stored.criterion_evaluation.evaluation_id == evaluation_id
        assert stored.status == "completed"
        assert db.query(StudioImprovementTask).filter_by(
            project_id=project["id"], recommendation_id=recommendation["id"]
        ).count() == 1
        assert db.query(StudioImprovementTaskEvent).filter_by(task_id=stored.id).count() == 2
    progress_url = f"/api/studio/projects/{project['id']}/progress"
    progress = client.get(progress_url, headers=owner_headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["evaluation_history"][0]["evaluation_id"] == evaluation_id
    assert progress.json()["tasks_total"] == 2
    assert progress.json()["tasks_completed"] == 1
    assert progress.json()["tasks_pending"] == 1
    assert progress.json()["recommendations_total"] == len(recommendations)
    assert progress.json()["recommendations_addressed"] == 1
    assert progress.json()["recommendations_unresolved"] == len(recommendations) - 1
    assert progress.json()["task_status_change_count"] == 1

    viewer = _register(client, prefix, "task-viewer")
    with test_session() as db:
        db.add(StudioProjectMember(
            project_id=project["id"],
            user_id=viewer["user"]["id"],
            permission="viewer",
            status="active",
            invited_by_id=student["user"]["id"],
        ))
        db.commit()
    assert client.get(task_url, headers=_auth(viewer["access_token"])).status_code == 200
    assert client.patch(task_url, headers=_auth(viewer["access_token"]), json={"status": "pending"}).status_code == 403

    outsider = _register(client, prefix, "task-outsider")
    assert client.get(task_url, headers=_auth(outsider["access_token"])).status_code == 404
    next_version = client.post(
        f"/api/studio/projects/{project['id']}/versions",
        headers=owner_headers,
        json={"change_summary": "Later version after task creation"},
    )
    assert next_version.status_code == 201, next_version.text
    assert client.get(task_url, headers=owner_headers).status_code == 200
    assert client.get(progress_url, headers=owner_headers).status_code == 200
    assert client.post(f"/api/studio/projects/{project['id']}/archive", headers=owner_headers).status_code == 200
    assert client.get(task_url, headers=owner_headers).status_code == 200
    assert client.patch(task_url, headers=owner_headers, json={"status": "in_progress"}).status_code == 409
