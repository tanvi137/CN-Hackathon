import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

import app.main as main
from app.database import Base


def test_migration_guard_rejects_unversioned_and_incomplete_schema(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'guard.sqlite'}")
    with pytest.raises(RuntimeError, match="incomplete"):
        main.verify_migration_schema(engine)
    Base.metadata.create_all(engine)
    with pytest.raises(RuntimeError, match="version is missing"):
        main.verify_migration_schema(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(128))"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('old')"))
    with pytest.raises(RuntimeError, match="required migration revision"):
        main.verify_migration_schema(engine)
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num=:v"), {"v": main.SCHEMA_REVISION})
    main.verify_migration_schema(engine)
    engine.dispose()


def test_development_mysql_never_creates_tables(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "engine", SimpleNamespace(dialect=SimpleNamespace(name="mysql"), dispose=lambda: None))
    monkeypatch.setattr(main, "settings", SimpleNamespace(ENVIRONMENT="development"))
    monkeypatch.setattr(main, "verify_migration_schema", lambda engine: calls.append(engine))
    monkeypatch.setattr(Base.metadata, "create_all", lambda **kw: pytest.fail("unexpected DDL"))
    monkeypatch.setenv("SQLITE_AUTO_CREATE", "1")

    async def run():
        async with main.lifespan(main.app):
            pass

    asyncio.run(run())
    assert calls == [main.engine]


def test_maintenance_blocks_application_requests(monkeypatch):
    monkeypatch.setenv("STUDIO_MAINTENANCE_TOKEN", "test-only-maintenance-token")
    client = TestClient(main.app)
    assert client.get("/health").status_code == 200
    assert client.get("/api/auth/me").status_code == 503
    assert client.get("/api/auth/me", headers={"X-Maintenance-Token": "wrong"}).status_code == 503
    assert client.get("/api/auth/me", headers={"X-Maintenance-Token": "test-only-maintenance-token"}).status_code == 401
    preflight = client.options("/api/auth/login", headers={
        "Origin": "http://localhost:5174",
        "Access-Control-Request-Method": "POST",
    })
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:5174"
