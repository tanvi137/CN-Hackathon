import ast
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import verify_password
from app.database import Base
from app.models import User, UserRole
from app.provision_judge import (
    DuplicateEmailError,
    ProvisioningError,
    _read_secret,
    create_judge_account,
)


@pytest.fixture
def judge_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with TestSession() as db:
        yield db
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_provisions_judge_with_existing_password_hashing(judge_session):
    password = "private-test-password"

    created = create_judge_account(
        judge_session,
        full_name="  Archive Judge  ",
        email="Judge.Example@Example.com",
        password=password,
    )

    stored = judge_session.query(User).filter(User.id == created.id).one()
    assert stored.full_name == "Archive Judge"
    assert stored.email == "judge.example@example.com"
    assert stored.role is UserRole.JUDGE
    assert stored.is_active is False
    assert stored.password_hash != password
    assert password not in stored.password_hash
    assert verify_password(password, stored.password_hash)


def test_duplicate_email_is_rejected_without_changing_existing_participant(judge_session):
    original = User(
        full_name="Existing Participant",
        email="same@example.com",
        password_hash="existing-password-hash",
        role=UserRole.PARTICIPANT,
    )
    judge_session.add(original)
    judge_session.commit()
    original_id = original.id

    with pytest.raises(DuplicateEmailError):
        create_judge_account(
            judge_session,
            full_name="Another User",
            email="SAME@example.com",
            password="private-test-password",
        )

    users = judge_session.query(User).all()
    assert len(users) == 1
    assert users[0].id == original_id
    assert users[0].role is UserRole.PARTICIPANT
    assert users[0].password_hash == "existing-password-hash"


@pytest.mark.parametrize(
    ("full_name", "email", "password"),
    [
        (" ", "valid@example.com", "valid-password"),
        ("Valid Judge", "not-an-email", "valid-password"),
        ("Valid Judge", "valid@example.com", ""),
        ("Valid Judge", "valid@example.com", "p" * 129),
    ],
)
def test_existing_registration_validation_is_reused(judge_session, full_name, email, password):
    with pytest.raises(ValidationError):
        create_judge_account(
            judge_session,
            full_name=full_name,
            email=email,
            password=password,
        )
    assert judge_session.query(User).count() == 0


def test_database_failure_rolls_back_and_reports_safe_error(judge_session):
    def fail_before_commit(_session):
        raise SQLAlchemyError("private driver details")

    event.listen(judge_session, "before_commit", fail_before_commit)
    try:
        with pytest.raises(ProvisioningError, match="no account was created") as error:
            create_judge_account(
                judge_session,
                full_name="Rollback Judge",
                email="rollback@example.com",
                password="private-test-password",
            )
    finally:
        event.remove(judge_session, "before_commit", fail_before_commit)

    assert "private driver details" not in str(error.value)
    assert judge_session.query(User).count() == 0


def test_password_prompt_refuses_echoing_fallback(monkeypatch):
    import app.provision_judge as provision_module

    def echoing_fallback(_prompt):
        raise provision_module.getpass.GetPassWarning("terminal unavailable")

    monkeypatch.setattr(provision_module.getpass, "getpass", echoing_fallback)
    with pytest.raises(ProvisioningError, match="secure interactive terminal"):
        _read_secret("Password: ")


def test_module_import_does_not_execute_provisioning():
    command_file = Path(__file__).parents[1] / "app" / "provision_judge.py"
    module_ast = ast.parse(command_file.read_text(encoding="utf-8"))
    top_level_calls = [
        node for node in module_ast.body
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
    ]
    assert top_level_calls == []
    assert "if __name__ == \"__main__\":" in command_file.read_text(encoding="utf-8")
