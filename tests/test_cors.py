import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import configure_cors


def client_for(configuration):
    application = FastAPI()
    configure_cors(application, configuration)

    @application.get("/probe")
    def probe():
        return {"ok": True}

    return TestClient(application)


@pytest.fixture
def development_settings(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    return Settings(_env_file=None, ENVIRONMENT="development")


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:5174", "http://localhost:5175"])
@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "DELETE"])
def test_development_preflight_allows_studio_requests(development_settings, origin, method):
    response = client_for(development_settings).options("/probe", headers={
        "Origin": origin,
        "Access-Control-Request-Method": method,
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"
    assert method in response.headers["access-control-allow-methods"].split(", ")
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "authorization" in allowed_headers
    assert "content-type" in allowed_headers


@pytest.mark.parametrize("origin", ["https://untrusted.example", "http://localhost:5176"])
def test_development_rejects_unapproved_origins(development_settings, origin):
    client = client_for(development_settings)
    response = client.options("/probe", headers={
        "Origin": origin, "Access-Control-Request-Method": "PATCH",
    })
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-origin" not in client.get("/probe", headers={"Origin": origin}).headers


def test_production_uses_only_explicit_origins(tmp_path):
    configuration = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DATABASE_URL="sqlite:///unused-cors-test.db",
        SECRET_KEY=secrets.token_urlsafe(48),
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        CORS_ORIGINS="https://frontend.example",
        REDIS_URL="rediss://redis.example/0",
        UPLOAD_STORAGE_BACKEND="local",
        UPLOAD_STORAGE_PATH=str(tmp_path / "uploads"),
        MALWARE_SCANNER="clamav",
        CLAMAV_HOST="clamav.example",
    )
    client = client_for(configuration)
    for origin, expected in [("https://frontend.example", 200), ("http://localhost:5174", 400)]:
        response = client.options("/probe", headers={
            "Origin": origin, "Access-Control-Request-Method": "DELETE",
        })
        assert response.status_code == expected
        if expected == 400:
            assert "access-control-allow-origin" not in response.headers
        else:
            assert response.headers["access-control-allow-origin"] == origin
