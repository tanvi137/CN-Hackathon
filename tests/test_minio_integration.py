"""Opt-in adapter integration checks against the isolated local MinIO test service."""

import os
from uuid import uuid4

import pytest


if os.environ.get("STAGE2_MINIO_INTEGRATION") != "1":
    pytest.skip(
        "Set STAGE2_MINIO_INTEGRATION=1 to run isolated MinIO integration checks.",
        allow_module_level=True,
    )

from minio_test_safety import require_minio_test_configuration  # noqa: E402

require_minio_test_configuration()

# Import application configuration/storage only after every guard has passed.
from app.config import settings  # noqa: E402
from app.storage import build_storage  # noqa: E402


if (
    settings.ENVIRONMENT != "test"
    or settings.UPLOAD_STORAGE_BACKEND != "s3"
    or settings.S3_BUCKET != "hidden-scroll-minio-test"
    or settings.S3_ENDPOINT_URL != os.environ["S3_ENDPOINT_URL"]
    or not settings.S3_PREFIX.startswith("stage2/")
):
    raise RuntimeError("Loaded application settings do not match the guarded MinIO test configuration.")


@pytest.fixture(scope="module")
def minio_storage():
    return build_storage()


def test_minio_adapter_upload_metadata_stream_delete_and_verify(minio_storage, tmp_path):
    key = f"adapter-check-{uuid4().hex}.txt"
    content = f"synthetic MinIO adapter fixture {uuid4().hex}".encode()
    source = tmp_path / "synthetic.txt"
    source.write_bytes(content)
    created = False
    try:
        assert not minio_storage.exists(key), "generated MinIO test key unexpectedly already exists"
        # If a multipart or network failure occurs after a partial write, still
        # clean this unique key. It was confirmed absent immediately beforehand.
        created = True
        minio_storage.put_file(key, source)
        assert minio_storage.exists(key)
        metadata = minio_storage.metadata(key)
        assert metadata is not None
        assert metadata["content_length"] == len(content)
        assert metadata["content_type"] == "application/octet-stream"
        assert b"".join(minio_storage.open_stream(key)) == content
    finally:
        if created:
            minio_storage.delete(key)
    assert not minio_storage.exists(key)


def test_minio_adapter_missing_object_is_not_found(minio_storage):
    key = f"missing-check-{uuid4().hex}.txt"
    assert not minio_storage.exists(key)
    assert minio_storage.metadata(key) is None
