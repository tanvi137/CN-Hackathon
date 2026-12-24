"""Opt-in API authorization integration against the isolated local MinIO service."""

import os
from pathlib import Path
from uuid import uuid4

import pytest


if os.environ.get("STAGE2_MINIO_API_INTEGRATION") != "1":
    pytest.skip(
        "Set STAGE2_MINIO_API_INTEGRATION=1 to run isolated MinIO API integration checks.",
        allow_module_level=True,
    )


from minio_test_safety import require_minio_test_configuration  # noqa: E402

require_minio_test_configuration(exact_endpoint="http://127.0.0.1:9002")
if os.environ.get("REDIS_URL"):
    raise RuntimeError("Unset REDIS_URL so the MinIO API test cannot contact a Redis service.")

# Application imports happen only after the opt-in and all isolated-target
# checks pass. The route dependency is not overridden, so requests use S3.
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.auth import create_access_token  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import Base, engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.malware import ScanResult, ScanState, get_scanner  # noqa: E402
from app.models import (  # noqa: E402
    Submission,
    SubmissionStatus,
    Team,
    TeamMember,
    User,
    UserRole,
)
from app.rate_limiting import get_rate_limit_store  # noqa: E402
from app.routers.submissions import get_document_storage  # noqa: E402
from app.storage import build_storage  # noqa: E402


if (
    settings.ENVIRONMENT != "test"
    or settings.UPLOAD_STORAGE_BACKEND != "s3"
    or settings.DATABASE_URL != os.environ["DATABASE_URL"]
    or settings.S3_BUCKET != "hidden-scroll-minio-test"
    or settings.S3_ENDPOINT_URL != "http://127.0.0.1:9002"
    or settings.S3_PREFIX != os.environ["S3_PREFIX"]
    or not settings.S3_PREFIX.startswith("stage2/")
):
    raise RuntimeError("Loaded application settings do not match the guarded MinIO API test configuration.")


class CleanTestScanner:
    def scan(self, _source_path):
        return ScanResult(ScanState.CLEAN)


class FailedTestScanner:
    def scan(self, _source_path):
        return ScanResult(ScanState.FAILED)


def _auth(user_id: int, role: UserRole) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role)}"}


def _object_keys_under_test_prefix(storage) -> list[str]:
    prefix = f"{storage.prefix}/"
    response = storage.client.list_objects_v2(
        Bucket=storage.bucket,
        Prefix=prefix,
        MaxKeys=1000,
    )
    if response.get("IsTruncated"):
        raise RuntimeError("MinIO API test prefix contains too many objects; refusing cleanup.")
    return [item["Key"] for item in response.get("Contents", [])]


@pytest.fixture
def minio_api(monkeypatch):
    # Each test gets a fresh namespace. Verify it is empty before any API call;
    # teardown then only removes objects created below this unique prefix.
    test_prefix = f"{settings.S3_PREFIX.rstrip('/')}/api-{uuid4().hex}"
    monkeypatch.setattr(settings, "S3_PREFIX", test_prefix)
    if get_document_storage in app.dependency_overrides:
        raise RuntimeError("Refusing to run MinIO API tests with a storage dependency override.")
    storage = build_storage()
    if _object_keys_under_test_prefix(storage):
        raise RuntimeError("Unique MinIO API test prefix is unexpectedly non-empty; refusing to modify it.")

    test_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    original_overrides = {
        dependency: app.dependency_overrides.get(dependency)
        for dependency in (get_db, get_scanner, get_rate_limit_store)
    }
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_scanner] = CleanTestScanner
    app.dependency_overrides[get_rate_limit_store] = lambda: None

    try:
        # App lifespan creates schema only on the guarded temporary SQLite DB.
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, test_session, storage
    finally:
        try:
            for object_key in _object_keys_under_test_prefix(storage):
                relative_key = object_key[len(storage.prefix) + 1:]
                storage.delete(relative_key)
        finally:
            for dependency, original in original_overrides.items():
                if original is None:
                    app.dependency_overrides.pop(dependency, None)
                else:
                    app.dependency_overrides[dependency] = original
            Base.metadata.drop_all(bind=engine)
            engine.dispose()


def _seed_access_fixture(test_session, label: str):
    suffix = uuid4().hex
    with test_session() as db:
        # Assignment response schemas validate judge.email as EmailStr; the
        # reserved .test TLD is intentionally rejected by email-validator.
        owner = User(
            full_name="MinIO Participant",
            email=f"minio-owner-{suffix}@example.com",
            password_hash="unused-test-hash",
            role=UserRole.PARTICIPANT,
        )
        outsider = User(
            full_name="Unrelated Participant",
            email=f"minio-outsider-{suffix}@example.com",
            password_hash="unused-test-hash",
            role=UserRole.PARTICIPANT,
        )
        assigned_judge = User(
            full_name="Assigned Judge",
            email=f"minio-assigned-judge-{suffix}@example.com",
            password_hash="unused-test-hash",
            role=UserRole.JUDGE,
        )
        unassigned_judge = User(
            full_name="Unassigned Judge",
            email=f"minio-unassigned-judge-{suffix}@example.com",
            password_hash="unused-test-hash",
            role=UserRole.JUDGE,
        )
        admin = User(
            full_name="MinIO Admin",
            email=f"minio-admin-{suffix}@example.com",
            password_hash="unused-test-hash",
            role=UserRole.ADMIN,
        )
        db.add_all([owner, outsider, assigned_judge, unassigned_judge, admin])
        db.flush()

        team = Team(
            name=f"MinIO {label} {suffix}",
            track="Isolated S3 Integration",
            kamon_symbol="mitsudomoe",
            invite_code=suffix[:12].upper(),
            created_by=owner.id,
        )
        db.add(team)
        db.flush()
        db.add(TeamMember(team_id=team.id, user_id=owner.id, role_in_team="Builder"))
        submission = Submission(
            team_id=team.id,
            title="MinIO integration submission",
            tagline="Synthetic S3 route fixture",
            description="Temporary SQLite and MinIO integration test data.",
            repo_url="https://example.test/minio-integration",
            status=SubmissionStatus.DRAFT,
        )
        db.add(submission)
        db.commit()
        result = {
            "owner_id": owner.id,
            "outsider_id": outsider.id,
            "assigned_judge_id": assigned_judge.id,
            "unassigned_judge_id": unassigned_judge.id,
            "admin_id": admin.id,
            "submission_id": submission.id,
        }

    return {
        **result,
        "owner_headers": _auth(result["owner_id"], UserRole.PARTICIPANT),
        "outsider_headers": _auth(result["outsider_id"], UserRole.PARTICIPANT),
        "assigned_judge_headers": _auth(result["assigned_judge_id"], UserRole.JUDGE),
        "unassigned_judge_headers": _auth(result["unassigned_judge_id"], UserRole.JUDGE),
        "admin_headers": _auth(result["admin_id"], UserRole.ADMIN),
    }


def test_s3_api_upload_download_authorization_and_scan_state(minio_api):
    client, test_session, storage = minio_api
    users = _seed_access_fixture(test_session, "access")
    content = f"synthetic clean upload {uuid4().hex}".encode()

    uploaded = client.post(
        f"/api/submissions/{users['submission_id']}/document",
        headers=users["owner_headers"],
        files={"file": ("synthetic.txt", content, "text/plain")},
    )
    assert uploaded.status_code == 200
    document_url = uploaded.json()["document_url"]
    filename = Path(document_url).name
    assert "quarantine" not in document_url

    owner_download = client.get(document_url, headers=users["owner_headers"])
    assert owner_download.status_code == 200
    assert owner_download.content == content

    unrelated_download = client.get(document_url, headers=users["outsider_headers"])
    assert unrelated_download.status_code == 404
    quarantine_download = client.get(
        f"/uploads/scroll_docs/quarantine/{filename}",
        headers=users["owner_headers"],
    )
    assert quarantine_download.status_code == 404

    sealed = client.post(
        f"/api/submissions/{users['submission_id']}/seal",
        headers=users["owner_headers"],
    )
    assert sealed.status_code == 200
    assigned = client.post(
        "/api/admin/assignments",
        headers=users["admin_headers"],
        json={
            "submission_id": users["submission_id"],
            "judge_id": users["assigned_judge_id"],
        },
    )
    assert assigned.status_code == 201

    assigned_download = client.get(document_url, headers=users["assigned_judge_headers"])
    assert assigned_download.status_code == 200
    assert assigned_download.content == content
    unassigned_download = client.get(document_url, headers=users["unassigned_judge_headers"])
    assert unassigned_download.status_code == 404
    admin_download = client.get(document_url, headers=users["admin_headers"])
    assert admin_download.status_code == 200
    assert admin_download.content == content

    for scan_state in (ScanState.PENDING, ScanState.INFECTED, ScanState.FAILED):
        with test_session() as db:
            submission = db.get(Submission, users["submission_id"])
            submission.document_scan_status = scan_state.value
            db.commit()
        denied = client.get(document_url, headers=users["owner_headers"])
        assert denied.status_code == 404

    assert storage.exists(filename)


def test_s3_api_invalid_upload_and_failed_scan_never_become_clean(minio_api, monkeypatch):
    client, test_session, storage = minio_api
    users = _seed_access_fixture(test_session, "failed-scan")

    invalid = client.post(
        f"/api/submissions/{users['submission_id']}/document",
        headers=users["owner_headers"],
        files={"file": ("not-allowed.exe", b"synthetic invalid upload", "application/octet-stream")},
    )
    assert invalid.status_code == 400
    with test_session() as db:
        submission = db.get(Submission, users["submission_id"])
        assert submission.document_url is None
        assert submission.document_scan_status != ScanState.CLEAN.value

    monkeypatch.setitem(app.dependency_overrides, get_scanner, FailedTestScanner)
    failed = client.post(
        f"/api/submissions/{users['submission_id']}/document",
        headers=users["owner_headers"],
        files={"file": ("scan-failed.txt", b"synthetic failed scan fixture", "text/plain")},
    )
    assert failed.status_code == 503
    with test_session() as db:
        submission = db.get(Submission, users["submission_id"])
        assert submission.document_url is None
        assert submission.document_scan_status == ScanState.FAILED.value

    # Scanner failure should remove its quarantine object; only this test's
    # already-confirmed-empty random prefix is inspected.
    assert _object_keys_under_test_prefix(storage) == []
