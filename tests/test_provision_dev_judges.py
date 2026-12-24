from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.provision_dev_judges import (
    UnsafeDatabaseTargetError,
    _validate_development_target,
    provision_dev_judge,
)


DEV_URL = "mysql+pymysql://test-user:test-password@db:3306/hidden_scroll_dev"


@pytest.mark.parametrize(
    ("environment", "url"),
    [
        ("production", DEV_URL),
        ("development", "mysql+pymysql://u:p@db:3306/hidden_scroll"),
        ("development", "mysql+pymysql://u:p@other:3306/hidden_scroll_dev"),
        ("development", "mysql+pymysql://u:p@db:3307/hidden_scroll_dev"),
        ("development", "sqlite:///./hidden_scroll.db"),
    ],
)
def test_rejects_incorrect_database_target(environment, url):
    with pytest.raises(UnsafeDatabaseTargetError):
        _validate_development_target(environment, url)


def test_rejects_wrong_connected_database_before_judge_helper(monkeypatch):
    engine = create_engine("sqlite://")
    engine.url = make_url(DEV_URL)
    db = Mock()
    db.get_bind.return_value = engine
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: "hidden_scroll")
    helper = Mock(side_effect=AssertionError("must not reach account creation"))
    monkeypatch.setitem(
        __import__("sys").modules,
        "app.provision_judge",
        SimpleNamespace(create_judge_account=helper),
    )

    with pytest.raises(UnsafeDatabaseTargetError):
        provision_dev_judge(
            db,
            environment="development",
            database_url=DEV_URL,
            full_name="Temporary Judge",
            email="temporary@example.com",
            password="private-test-password",
        )

    db.execute.assert_called_once()
    helper.assert_not_called()
    engine.dispose()


def test_rejects_bad_configured_target_without_querying_or_creating(monkeypatch):
    engine = create_engine("sqlite://")
    engine.url = make_url(DEV_URL)
    db = Mock()
    db.get_bind.return_value = engine

    with pytest.raises(UnsafeDatabaseTargetError):
        provision_dev_judge(
            db,
            environment="development",
            database_url="mysql+pymysql://u:p@db:3306/hidden_scroll",
            full_name="Temporary Judge",
            email="temporary@example.com",
            password="private-test-password",
        )

    db.execute.assert_not_called()
    engine.dispose()
