import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import verify_password
from app.database import Base
from app.models import User, UserRole
from app.provision_admin import (
    DuplicateEmailError,
    ProvisioningError,
    UnsafeDatabaseTargetError,
    _validate_development_target,
    create_admin_account,
)


@pytest.fixture
def admin_session():
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=test_engine)
    test_session_factory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_engine,
    )
    with test_session_factory() as db:
        yield db
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def _present_development_url_for_sqlite_session(db):
    """Simulate the guarded target URL while retaining the SQLite test engine."""
    test_engine = db.get_bind()
    original_url = test_engine.url
    test_engine.url = make_url(
        "mysql+pymysql://unit-test:unit-test@db:3306/hidden_scroll_dev"
    )
    return test_engine, original_url


def test_creates_admin_with_project_hash_and_explicit_admin_role(admin_session):
    password = "private-admin-test-password"
    test_engine, original_url = _present_development_url_for_sqlite_session(
        admin_session
    )
    try:
        created = create_admin_account(
            admin_session,
            full_name="  Archive Admin  ",
            email="Admin.Example@Example.com",
            password=password,
        )
    finally:
        test_engine.url = original_url

    stored = admin_session.query(User).filter(User.id == created.id).one()
    assert stored.full_name == "Archive Admin"
    assert stored.email == "admin.example@example.com"
    assert stored.role is UserRole.ADMIN
    assert stored.password_hash != password
    assert password not in stored.password_hash
    assert verify_password(password, stored.password_hash)


def test_duplicate_email_is_rejected_without_changing_existing_account(admin_session):
    original = User(
        full_name="Existing Participant",
        email="same@example.com",
        password_hash="existing-password-hash",
        role=UserRole.PARTICIPANT,
    )
    admin_session.add(original)
    admin_session.commit()
    original_id = original.id

    test_engine, original_url = _present_development_url_for_sqlite_session(
        admin_session
    )
    try:
        with pytest.raises(DuplicateEmailError):
            create_admin_account(
                admin_session,
                full_name="Another Admin",
                email="SAME@example.com",
                password="private-admin-test-password",
            )
    finally:
        test_engine.url = original_url

    users = admin_session.query(User).all()
    assert len(users) == 1
    assert users[0].id == original_id
    assert users[0].role is UserRole.PARTICIPANT
    assert users[0].password_hash == "existing-password-hash"


@pytest.mark.parametrize(
    ("full_name", "email", "password"),
    [
        (" ", "valid@example.com", "valid-password"),
        ("Valid Admin", "not-an-email", "valid-password"),
            ("Valid Admin", "valid@example.com", ""),
        ("Valid Admin", "valid@example.com", "p" * 129),
    ],
)
def test_invalid_input_is_rejected_without_creating_user(
    admin_session, full_name, email, password
):
    test_engine, original_url = _present_development_url_for_sqlite_session(
        admin_session
    )
    try:
        with pytest.raises(ValidationError):
            create_admin_account(
                admin_session,
                full_name=full_name,
                email=email,
                password=password,
            )
    finally:
        test_engine.url = original_url
    assert admin_session.query(User).count() == 0


def test_database_failure_rolls_back_and_leaves_no_user(admin_session):
    def fail_before_commit(_session):
        raise SQLAlchemyError("private test driver details")

    event.listen(admin_session, "before_commit", fail_before_commit)
    test_engine, original_url = _present_development_url_for_sqlite_session(
        admin_session
    )
    try:
        with pytest.raises(ProvisioningError, match="no account was created") as error:
            create_admin_account(
                admin_session,
                full_name="Rollback Admin",
                email="rollback-admin@example.com",
                password="private-admin-test-password",
            )
    finally:
        event.remove(admin_session, "before_commit", fail_before_commit)
        test_engine.url = original_url

    assert "private test driver details" not in str(error.value)
    assert admin_session.query(User).count() == 0


@pytest.mark.parametrize(
    ("environment", "database_url"),
    [
        (
            "development",
            "mysql+pymysql://operator:secret@localhost:3306/hidden_scroll_dev",
        ),
        (
            "development",
            "mysql+pymysql://operator:secret@db:3307/hidden_scroll_dev",
        ),
        (
            "development",
            "mysql+pymysql://operator:secret@db:3306/hidden_scroll",
        ),
        (
            "production",
            "mysql+pymysql://operator:secret@db:3306/hidden_scroll_dev",
        ),
        ("development", "sqlite:///./hidden_scroll_dev.db"),
    ],
)
def test_refuses_unapproved_database_target(environment, database_url):
    with pytest.raises(UnsafeDatabaseTargetError):
        _validate_development_target(
            environment=environment,
            database_url=make_url(database_url),
        )


def test_accepts_only_exact_development_target():
    _validate_development_target(
        environment="development",
        database_url=make_url(
            "mysql+pymysql://unit-test:unit-test@db:3306/hidden_scroll_dev"
        ),
    )


def test_direct_helper_rejects_sqlite_session_before_any_sql(admin_session):
    statements = []
    bound_engine = admin_session.get_bind()

    def record_sql(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(bound_engine, "before_cursor_execute", record_sql)
    try:
        with pytest.raises(UnsafeDatabaseTargetError):
            create_admin_account(
                admin_session,
                full_name="Unsafe Target Admin",
                email="unsafe-target@example.com",
                password="private-admin-test-password",
            )
    finally:
        event.remove(bound_engine, "before_cursor_execute", record_sql)

    assert statements == []


def test_direct_helper_rejects_missing_session_bind_before_any_sql():
    session_without_bind = SimpleNamespace(get_bind=lambda: None)
    with pytest.raises(UnsafeDatabaseTargetError):
        create_admin_account(
            session_without_bind,
            full_name="Missing Bind Admin",
            email="missing-bind@example.com",
            password="private-admin-test-password",
        )


def test_import_does_not_open_session_or_create_admin():
    command_file = Path(__file__).parents[1] / "app" / "provision_admin.py"
    source = command_file.read_text(encoding="utf-8")
    module_ast = ast.parse(source)

    top_level_calls = [
        node
        for node in module_ast.body
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
    ]
    main_guard = [
        node
        for node in module_ast.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    ]

    assert top_level_calls == []
    assert main_guard
