"""Private upload storage adapters; object keys are never public URLs."""

import os
import logging
from pathlib import Path
from typing import BinaryIO, Iterator, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import settings

logger = logging.getLogger("app.storage")


class PrivateStorage(Protocol):
    def put_file(self, key: str, source_path: Path) -> None: ...
    def open_stream(self, key: str) -> Iterator[bytes]: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def metadata(self, key: str) -> dict[str, object] | None: ...


class LocalPrivateStorage:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Invalid storage key")
        return path

    def put_file(self, key: str, source_path: Path) -> None:
        destination = self._path(key)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as pending:
                with source_path.open("rb") as source:
                    while chunk := source.read(1024 * 1024):
                        pending.write(chunk)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

    def open_stream(self, key: str) -> Iterator[bytes]:
        path = self._path(key)

        def chunks():
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    yield chunk

        return chunks()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def metadata(self, key: str) -> dict[str, object] | None:
        path = self._path(key)
        if not path.is_file():
            return None
        stat = path.stat()
        return {"content_length": stat.st_size, "last_modified": stat.st_mtime}

    def ping(self) -> bool:
        return self.root.is_dir() and os.access(self.root, os.R_OK | os.W_OK)


class S3PrivateStorage:
    def __init__(self, bucket: str, region: str | None, endpoint_url: str | None):
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            config=Config(
                connect_timeout=settings.S3_CONNECT_TIMEOUT_SECONDS,
                read_timeout=settings.S3_READ_TIMEOUT_SECONDS,
                retries={"mode": "standard", "total_max_attempts": settings.S3_MAX_ATTEMPTS},
            ),
        )
        self.prefix = settings.S3_PREFIX.strip("/")

    def _key(self, key: str) -> str:
        if "\\" in key or key.startswith("/") or ".." in Path(key).parts:
            raise ValueError("Invalid storage key")
        return f"{self.prefix}/{key}" if self.prefix else key

    def put_file(self, key: str, source_path: Path) -> None:
        self.client.upload_file(
            str(source_path),
            self.bucket,
            self._key(key),
            ExtraArgs={"ContentType": "application/octet-stream"},
        )

    def open_stream(self, key: str) -> Iterator[bytes]:
        response = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
        body = response["Body"]

        def chunks():
            try:
                while chunk := body.read(1024 * 1024):
                    yield chunk
            except Exception as exc:
                logger.warning(
                    "s3_object_stream_failed",
                    extra={"event": "s3_object_stream_failed", "exception_type": type(exc).__name__},
                )
                raise RuntimeError("Private object stream failed") from None
            finally:
                try:
                    body.close()
                except Exception as exc:
                    logger.warning(
                        "s3_object_stream_close_failed",
                        extra={"event": "s3_object_stream_close_failed", "exception_type": type(exc).__name__},
                    )

        return chunks()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._key(key))

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return False
            raise

    def metadata(self, key: str) -> dict[str, object] | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=self._key(key))
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return None
            raise
        return {
            "content_length": response.get("ContentLength"),
            "last_modified": response.get("LastModified"),
            "etag": response.get("ETag"),
            "content_type": response.get("ContentType"),
        }

    def ping(self) -> bool:
        self.client.head_bucket(Bucket=self.bucket)
        return True


def build_storage(*, local_root: Path | str | None = None) -> PrivateStorage:
    if settings.UPLOAD_STORAGE_BACKEND == "s3":
        if not settings.S3_BUCKET:
            raise RuntimeError("S3_BUCKET is required for S3 upload storage")
        return S3PrivateStorage(settings.S3_BUCKET, settings.S3_REGION, settings.S3_ENDPOINT_URL)
    return LocalPrivateStorage(local_root or settings.UPLOAD_STORAGE_PATH)

