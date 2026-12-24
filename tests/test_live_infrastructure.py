"""Opt-in integration checks against local Redis and ClamAV services.

Run from a temporary working directory with STAGE21_LIVE_INFRA=1 and explicit
isolated SQLite, secret, Redis, ClamAV, and local-storage environment settings.
The module deliberately skips before importing the application by default.
"""

import os
import asyncio
from pathlib import Path
from urllib.parse import urlsplit
import hashlib
import hmac
import secrets
import subprocess
import sys
import time

import pytest

if os.environ.get("STAGE21_LIVE_INFRA") != "1":
    pytest.skip("Set STAGE21_LIVE_INFRA=1 for local live-service checks.", allow_module_level=True)

if (Path.cwd() / ".env").exists():
    pytest.skip("Refusing live checks from a directory containing .env; use a clean temporary cwd.", allow_module_level=True)

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app import rate_limiting as rate_limiting_module
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.malware import ClamAVScanner, ScanState, get_scanner
from app.models import Submission
from app.rate_limiting import RedisRateLimitStore, get_rate_limit_store
from app.routers.submissions import get_document_storage
from app.storage import LocalPrivateStorage


def _validate_isolated_settings() -> None:
    if settings.ENVIRONMENT.lower() not in {"development", "test"}:
        pytest.fail("Live integration checks require development/test environment mode.")
    if not settings.DATABASE_URL.startswith("sqlite:"):
        pytest.fail("Live integration checks refuse non-SQLite application databases.")
    from sqlalchemy.engine import make_url

    database_name = make_url(settings.DATABASE_URL).database
    if database_name not in {None, "", ":memory:"}:
        database_path = Path(database_name)
        if not database_path.is_absolute():
            database_path = Path.cwd() / database_path
        if not database_path.resolve().is_relative_to(Path.cwd().resolve()):
            pytest.fail("Live integration SQLite database must be inside the temporary working directory.")
    redis = urlsplit(settings.REDIS_URL or "")
    if redis.scheme != "redis" or redis.hostname not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("Live integration checks require a local Redis URL.")
    if settings.MALWARE_SCANNER != "clamav" or settings.CLAMAV_HOST not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("Live integration checks require a local ClamAV daemon.")
    if settings.UPLOAD_STORAGE_BACKEND != "local":
        pytest.fail("Live integration checks require local private storage.")


_validate_isolated_settings()

def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def live_api(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    live_store = RedisRateLimitStore(settings.REDIS_URL)
    assert live_store.ping(), "configured local Redis did not respond to PING"
    monkeypatch.setattr(rate_limiting_module, "_store", live_store)
    monkeypatch.setattr(settings, "LOGIN_IP_LIMIT", 100)
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_LIMIT", 2)
    monkeypatch.setattr(settings, "REGISTER_IP_LIMIT", 100)
    monkeypatch.setattr(settings, "UPLOAD_IP_LIMIT", 5)
    monkeypatch.setattr(settings, "UPLOAD_USER_LIMIT", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_WINDOW_SECONDS", 60)

    def override_db():
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_rate_limit_store] = lambda: live_store
    private_storage = LocalPrivateStorage(tmp_path / "private")
    app.dependency_overrides[get_document_storage] = lambda: private_storage
    identity_keys: set[tuple[str, str]] = set()
    try:
        with TestClient(app) as client:
            yield client, test_session, live_store, identity_keys, private_storage
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_rate_limit_store, None)
        app.dependency_overrides.pop(get_document_storage, None)
        app.dependency_overrides.pop(get_scanner, None)
        redis_client = Redis.from_url(settings.REDIS_URL)
        secret = settings.SECRET_KEY.encode()
        identities = set(identity_keys)
        identities.update(
            {
                ("login:ip", "testclient"),
                ("register:ip", "testclient"),
                ("upload:ip", "testclient"),
            }
        )
        for scope, identity in identities:
            fingerprint = hmac.new(secret, identity.encode(), hashlib.sha256).hexdigest()
            redis_client.delete(f"hidden-scroll:rate:{scope}:{fingerprint}")
        redis_client.close()
        engine.dispose()


def _register(client: TestClient, email: str) -> dict:
    response = client.post(
        "/api/auth/register",
        json={"full_name": "Stage 2.1 Test", "email": email, "password": "Stage21-test-password"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _submission(client: TestClient, token: str, name: str) -> int:
    team = client.post(
        "/api/teams",
        headers=_auth(token),
        json={"name": name, "track": "Open Innovation", "kamon_symbol": "mitsudomoe", "role_in_team": "Lead"},
    )
    assert team.status_code == 201, team.text
    response = client.post(
        "/api/submissions",
        headers=_auth(token),
        json={
            "team_id": team.json()["id"],
            "title": "Live scan test",
            "tagline": "Synthetic infrastructure check",
            "description": "Temporary test data stored only in isolated fixtures.",
            "repo_url": "https://example.com/stage21-test",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_live_login_ip_buckets_are_separate_from_account_buckets(live_api, monkeypatch):
    _client, _test_session, _store, identity_keys, _private_storage = live_api
    monkeypatch.setattr(settings, "LOGIN_IP_LIMIT", 1)
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_LIMIT", 100)
    first_email = f"stage21-ip-a-{secrets.token_hex(5)}@example.com"
    second_email = f"stage21-ip-b-{secrets.token_hex(5)}@example.com"
    first_ip = "198.51.100.71"
    second_ip = "198.51.100.72"
    identity_keys.update(
        {
            ("login:account", first_email),
            ("login:account", second_email),
            ("login:ip", first_ip),
            ("login:ip", second_ip),
        }
    )

    async def attempt(ip: str, email: str) -> int:
        transport = ASGITransport(app=app, client=(ip, 5100))
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/auth/login",
                data={"username": email, "password": "synthetic-wrong-password"},
            )
            return response.status_code

    first = asyncio.run(attempt(first_ip, first_email))
    same_ip_other_account = asyncio.run(attempt(first_ip, second_email))
    other_ip_same_account = asyncio.run(attempt(second_ip, first_email))
    assert (first, same_ip_other_account, other_ip_same_account) == (401, 429, 401)


def test_live_redis_counter_is_shared_between_processes_and_expires(tmp_path):
    client = Redis.from_url(settings.REDIS_URL)
    key = f"stage21:integration:{secrets.token_hex(16)}"
    code = (
        "import sys; from app.rate_limiting import RedisRateLimitStore; "
        "ok,ttl=RedisRateLimitStore(sys.argv[1]).consume(sys.argv[2],2,3); "
        "print(('1' if ok else '0')+':'+str(ttl))"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    try:
        observations = []
        for _worker in ("worker-a", "worker-b", "worker-b-restarted"):
            result = subprocess.run(
                [sys.executable, "-c", code, settings.REDIS_URL, key],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            allowed, ttl = result.stdout.strip().split(":")
            observations.append((allowed, int(ttl)))
        assert [item[0] for item in observations] == ["1", "1", "0"]
        assert all(0 < ttl <= 3 for _, ttl in observations)
        time.sleep(3.2)
        assert not client.exists(key)
        result = subprocess.run(
            [sys.executable, "-c", code, settings.REDIS_URL, key],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        assert result.stdout.startswith("1:")
    finally:
        client.delete(key)
        client.close()


def test_live_redis_and_clamav_upload_pipeline_is_private_and_fails_closed(live_api, monkeypatch):
    client, test_session, _store, identity_keys, private_storage = live_api
    scanner = ClamAVScanner(settings.CLAMAV_HOST, settings.CLAMAV_PORT, timeout=5)
    assert scanner.ping(), "configured local ClamAV daemon did not respond to PING"

    people = []
    submissions = []
    for label in ("owner", "other", "infected", "failed", "ip-blocked"):
        email = f"stage21-{label}-{secrets.token_hex(5)}@example.com"
        person = _register(client, email)
        people.append(person)
        identity_keys.add(("login:account", email))
        identity_keys.add(("upload:identity", str(person["user"]["id"])))
        submissions.append(_submission(client, person["access_token"], f"Stage21 {label} clan"))

    owner, other, infected_user, failed_user, ip_blocked = people
    owner_sub, other_sub, infected_sub, failed_sub, ip_sub = submissions

    owner_email = owner["user"]["email"]
    bad_attempts = [
        client.post("/api/auth/login", data={"username": owner_email, "password": "incorrect"})
        for _ in range(2)
    ]
    assert [r.status_code for r in bad_attempts] == [401, 401]
    limited = client.post("/api/auth/login", data={"username": owner_email, "password": "incorrect"})
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) >= 1
    identity_keys.add(("login:account", owner_email))
    assert client.post(
        "/api/auth/login", data={"username": other["user"]["email"], "password": "Stage21-test-password"}
    ).status_code == 200
    identity_keys.add(("login:account", other["user"]["email"]))

    clean_bytes = b"Harmless Stage 2.1 live ClamAV fixture."
    clean = client.post(
        f"/api/submissions/{owner_sub}/document",
        headers=_auth(owner["access_token"]),
        files={"file": ("clean.txt", clean_bytes, "text/plain")},
    )
    assert clean.status_code == 200, clean.text
    clean_url = clean.json()["document_url"]
    clean_name = Path(clean_url).name
    assert clean_name != "clean.txt" and clean_name.startswith(f"scroll_{owner_sub}_")
    repeated = client.post(
        f"/api/submissions/{owner_sub}/document",
        headers=_auth(owner["access_token"]),
        files={"file": ("repeat.txt", b"another harmless fixture", "text/plain")},
    )
    assert repeated.status_code == 429 and int(repeated.headers["Retry-After"]) >= 1

    other_clean = client.post(
        f"/api/submissions/{other_sub}/document",
        headers=_auth(other["access_token"]),
        files={"file": ("other.txt", b"harmless fixture for another user", "text/plain")},
    )
    assert other_clean.status_code == 200, other_clean.text
    download = client.get(clean_url, headers=_auth(owner["access_token"]))
    assert download.status_code == 200 and download.content == clean_bytes
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert client.get(clean_url).status_code == 401
    assert client.get(clean_url, headers=_auth(other["access_token"])).status_code == 404
    stored_path = private_storage.root / clean_name
    assert stored_path.is_file() and stored_path.stat().st_mode & 0o777 == 0o600
    sentinel = private_storage.root.parent / "outside.txt"
    sentinel.write_text("outside the private storage root", encoding="utf-8")
    with pytest.raises(ValueError):
        private_storage.exists("../outside.txt")
    assert sentinel.read_text(encoding="utf-8") == "outside the private storage root"

    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    infected_response = client.post(
        f"/api/submissions/{infected_sub}/document",
        headers=_auth(infected_user["access_token"]),
        files={"file": ("synthetic-check.txt", eicar, "text/plain")},
    )
    assert infected_response.status_code == 400
    with test_session() as db:
        row = db.get(Submission, infected_sub)
        assert row.document_scan_status == ScanState.INFECTED.value and row.document_url is None
    assert not list((private_storage.root / "quarantine").glob("*"))

    broken_scanner = ClamAVScanner("127.0.0.1", 1, timeout=0.25)
    app.dependency_overrides[get_scanner] = lambda: broken_scanner
    failed_response = client.post(
        f"/api/submissions/{failed_sub}/document",
        headers=_auth(failed_user["access_token"]),
        files={"file": ("scanner-failure.txt", b"harmless scanner failure fixture", "text/plain")},
    )
    app.dependency_overrides.pop(get_scanner, None)
    assert failed_response.status_code == 503
    with test_session() as db:
        row = db.get(Submission, failed_sub)
        assert row.document_scan_status == ScanState.FAILED.value and row.document_url is None

    blocked_upload = client.post(
        f"/api/submissions/{ip_sub}/document",
        headers=_auth(ip_blocked["access_token"]),
        files={"file": ("blocked.txt", b"harmless IP-limit fixture", "text/plain")},
    )
    assert blocked_upload.status_code == 429 and int(blocked_upload.headers["Retry-After"]) >= 1

    # Simulate Redis unavailability for this isolated API client, without stopping
    # the shared service used by other local processes.
    unavailable = RedisRateLimitStore("redis://127.0.0.1:1/0")
    app.dependency_overrides[get_rate_limit_store] = lambda: unavailable
    monkeypatch.setattr(main_module, "get_rate_limit_store", lambda: unavailable)
    outage = client.post(
        "/api/auth/login",
        data={"username": ip_blocked["user"]["email"], "password": "Stage21-test-password"},
    )
    assert outage.status_code == 503 and "Stage21-test-password" not in outage.text
    app.dependency_overrides[get_rate_limit_store] = lambda: _store
    monkeypatch.setattr(main_module, "get_rate_limit_store", rate_limiting_module.get_rate_limit_store)
    recovered = client.post(
        "/api/auth/login",
        data={"username": ip_blocked["user"]["email"], "password": "Stage21-test-password"},
    )
    assert recovered.status_code == 200

    # Exercise production readiness checks without entering production startup
    # or connecting to a production database.
    private_storage.root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "UPLOAD_STORAGE_PATH", str(private_storage.root))
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    unavailable_store = RedisRateLimitStore("redis://127.0.0.1:1/0")
    monkeypatch.setattr(rate_limiting_module, "_store", unavailable_store)
    assert client.get("/ready").status_code == 503
    monkeypatch.setattr(rate_limiting_module, "_store", _store)
    assert client.get("/ready").status_code == 200

