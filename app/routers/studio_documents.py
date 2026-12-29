"""Immutable Studio version snapshots and private, version-bound documents."""

import codecs
import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import uuid
from urllib.parse import quote
import zipfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from starlette.datastructures import Headers
import jwt
import time
from app.models import StudioTextObject
from fastapi.responses import StreamingResponse
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.database import get_db
from app.document_extraction import EXTRACTOR_NAME, EXTRACTOR_VERSION, extract_file, serialize_content
from app.models import (
    StudioDocumentExtraction,
    StudioDocumentExtractionBlock,
    StudioProject,
    StudioProjectDocument,
    StudioProjectVersion,
    User,
)
from app.malware import ScanState, get_scanner
from app.rate_limiting import enforce_rate_limit, get_rate_limit_store
from app.routers.studio_projects import _json_read, _objectives_read, _project_access, require_studio_student
from app.routers.submissions import ALLOWED_MIME_TYPES, MAX_FILE_BYTES, get_document_storage
from app.schemas import (
    StudioDocumentExtractionOut,
    StudioDocumentOut,
    StudioExtractionBlockOut,
    StudioVersionCreate,
    StudioVersionOut,
)
from app.storage import PrivateStorage, build_storage
from app.config import settings
from app.malware import ScanResult
from app.studio_text_storage import StudioTextStorage, TEXT_LIMIT, STORAGE_PART_SIZE, validate_text
from app.studio_binary_validation import BINARY_LIMIT, PDF_LIMIT, validate_binary


router = APIRouter(prefix="/api/studio", tags=["Project Studio Documents and Versions"])
logger = logging.getLogger("app.studio_documents")
_STUDIO_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}


def get_studio_storage(db: Session = Depends(get_db)) -> PrivateStorage:
    fallback = None if settings.DOCUMENT_STORAGE_DISABLED else build_storage()
    if not settings.STUDIO_TEXT_UPLOADS_ENABLED:
        if fallback is None:
            raise HTTPException(status_code=503, detail="Document storage is temporarily unavailable.")
        return fallback
    revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    if revision != "0012_studio_text_objects":
        if fallback is not None:
            return fallback
        raise HTTPException(status_code=503, detail="Text upload storage has not been migrated yet.")
    return StudioTextStorage(db, fallback)


class ValidatedBinaryScanner:
    """Structural validation only; uploads remain private attachments."""
    def __init__(self, extension):
        self.extension = extension

    def scan(self, path: Path) -> ScanResult:
        return ScanResult(ScanState.CLEAN if validate_binary(path, self.extension) else ScanState.FAILED)


class ValidatedTextScanner:
    """Accept only bounded UTF-8 text, which is served as an attachment."""
    def scan(self, path: Path) -> ScanResult:
        return ScanResult(ScanState.CLEAN if validate_text(path) else ScanState.FAILED)


def _version_response(version: StudioProjectVersion) -> StudioVersionOut:
    return StudioVersionOut(
        id=version.id,
        project_id=version.project_id,
        version_number=version.version_number,
        created_by_id=version.created_by_id,
        title=version.title,
        category=version.category,
        academic_level=version.academic_level,
        academic_period=_json_read(version.academic_period),
        domain=version.domain,
        project_type=version.project_type,
        problem_statement=version.problem_statement,
        objectives=_objectives_read(version.objectives),
        proposed_solution=version.proposed_solution,
        technical_approach=version.technical_approach,
        constraints=_json_read(version.constraints),
        evaluation_expectations=_json_read(version.evaluation_expectations),
        additional_context=_json_read(version.additional_context),
        change_summary=version.change_summary,
        is_finalized=version.is_finalized,
        finalized_at=version.finalized_at,
        created_at=version.created_at,
    )


def _version_for_project(db: Session, project_id: int, version_id: int) -> StudioProjectVersion:
    version = db.query(StudioProjectVersion).filter(
        StudioProjectVersion.id == version_id,
        StudioProjectVersion.project_id == project_id,
    ).first()
    if version is None:
        raise HTTPException(status_code=404, detail="Project version not found.")
    return version


def _document_response(document: StudioProjectDocument, version_number: int) -> StudioDocumentOut:
    locator = (
        f"studio://projects/{document.project_id}/versions/{version_number}/"
        f"documents/{document.id}?sha256={document.sha256}"
    )
    return StudioDocumentOut(
        id=document.id,
        project_id=document.project_id,
        version_id=document.version_id,
        uploaded_by_id=document.uploaded_by_id,
        original_filename=document.original_filename,
        content_type=document.content_type,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        scan_status=document.scan_status,
        created_at=document.created_at,
        evidence_locator=locator,
    )


def _check_actual_content(path: Path, extension: str) -> bool:
    if extension == ".pdf":
        with path.open("rb") as stream:
            header = stream.read(8)
            stream.seek(max(0, path.stat().st_size - 2048))
            trailer = stream.read()
        return header.startswith(b"%PDF-") and b"%%EOF" in trailer
    if extension == ".docx":
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                names = {entry.filename for entry in entries}
                if (
                    len(entries) > 1000
                    or sum(entry.file_size for entry in entries) > 128 * 1024 * 1024
                    or "[Content_Types].xml" not in names
                    or "word/document.xml" not in names
                    or any(".." in Path(entry.filename).parts for entry in entries)
                    or archive.testzip() is not None
                ):
                    return False
                return True
        except (OSError, zipfile.BadZipFile, RuntimeError):
            return False
    if extension in {".txt", ".md"}:
        try:
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    decoded = chunk.decode("utf-8")
                    if "\x00" in decoded:
                        return False
            return path.stat().st_size > 0
        except (OSError, UnicodeDecodeError):
            return False
    return False


async def _stage_and_validate(file: UploadFile, extension: str, max_bytes: int = MAX_FILE_BYTES) -> tuple[Path, int, str]:
    digest = hashlib.sha256()
    total_bytes = 0
    decoder = codecs.getincrementaldecoder("utf-8")() if extension in {".txt", ".md"} else None
    pending = tempfile.NamedTemporaryFile(prefix="studio-quarantine-", delete=False)
    path = Path(pending.name)
    try:
        with pending:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(status_code=400, detail="File exceeds the allowed size limit.")
                if decoder:
                    try:
                        decoded = decoder.decode(chunk)
                    except UnicodeDecodeError:
                        raise HTTPException(status_code=400, detail="File type or content is invalid.") from None
                    if "\x00" in decoded:
                        raise HTTPException(status_code=400, detail="File type or content is invalid.")
                digest.update(chunk)
                pending.write(chunk)
        if decoder:
            try:
                decoder.decode(b"", final=True)
            except UnicodeDecodeError:
                raise HTTPException(status_code=400, detail="File type or content is invalid.") from None
        if total_bytes == 0 or not _check_actual_content(path, extension):
            raise HTTPException(status_code=400, detail="File type or content is invalid.")
        return path, total_bytes, digest.hexdigest()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()


@router.post(
    "/projects/{project_id}/versions",
    response_model=StudioVersionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_project_version(
    project_id: int,
    payload: StudioVersionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission == "viewer":
        raise HTTPException(status_code=403, detail="Project edit permission is required.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot create versions.")

    # Serialize version-number allocation and draft creation for this project.
    project = db.query(StudioProject).filter(StudioProject.id == project_id).with_for_update().one()
    draft = db.query(StudioProjectVersion.id).filter(
        StudioProjectVersion.project_id == project_id,
        StudioProjectVersion.is_finalized.is_(False),
    ).first()
    if draft is not None:
        raise HTTPException(status_code=409, detail="Finalize the existing draft version first.")
    latest = db.query(func.max(StudioProjectVersion.version_number)).filter(
        StudioProjectVersion.project_id == project_id
    ).scalar()
    version = StudioProjectVersion(
        project_id=project.id,
        version_number=(latest or 0) + 1,
        created_by_id=current_user.id,
        title=project.title,
        category=project.category,
        academic_level=project.academic_level,
        academic_period=project.academic_period,
        domain=project.domain,
        project_type=project.project_type,
        problem_statement=project.problem_statement,
        objectives=project.objectives,
        proposed_solution=project.proposed_solution,
        technical_approach=project.technical_approach,
        constraints=project.constraints,
        evaluation_expectations=project.evaluation_expectations,
        additional_context=project.additional_context,
        change_summary=payload.change_summary,
        is_finalized=False,
        created_at=datetime.now(timezone.utc),
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return _version_response(version)


@router.get("/projects/{project_id}/versions", response_model=list[StudioVersionOut])
def list_project_versions(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    versions = db.query(StudioProjectVersion).filter(
        StudioProjectVersion.project_id == project_id
    ).order_by(StudioProjectVersion.version_number.desc()).all()
    return [_version_response(version) for version in versions]


@router.get("/projects/{project_id}/versions/{version_id}", response_model=StudioVersionOut)
def get_project_version(
    project_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    return _version_response(_version_for_project(db, project_id, version_id))


@router.post("/projects/{project_id}/versions/{version_id}/finalize", response_model=StudioVersionOut)
def finalize_project_version(
    project_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    project, permission = _project_access(db, project_id, current_user)
    if permission == "viewer":
        raise HTTPException(status_code=403, detail="Project edit permission is required.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot finalize versions.")
    version = _version_for_project(db, project_id, version_id)
    if not version.is_finalized:
        version.is_finalized = True
        version.finalized_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(version)
    return _version_response(version)


@router.post(
    "/projects/{project_id}/versions/{version_id}/documents",
    response_model=StudioDocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_project_document(
    project_id: int,
    version_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
    rate_limit_store=Depends(get_rate_limit_store),
    storage: PrivateStorage = Depends(get_studio_storage),
    scanner=Depends(get_scanner),
):
    from app.config import settings

    enforce_rate_limit(
        request,
        scope="studio-upload",
        identity=str(current_user.id),
        limit=settings.UPLOAD_USER_LIMIT,
        store=rate_limit_store,
    )
    project, permission = _project_access(db, project_id, current_user)
    if permission == "viewer":
        raise HTTPException(status_code=403, detail="Project edit permission is required.")
    if project.status != "active":
        raise HTTPException(status_code=409, detail="Archived projects cannot receive documents.")
    version = _version_for_project(db, project_id, version_id)
    if version.is_finalized:
        raise HTTPException(status_code=409, detail="Finalized version documents are immutable.")

    original_filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if (
        not original_filename
        or len(original_filename) > 255
        or any(ord(character) < 32 or ord(character) == 127 for character in original_filename)
    ):
        raise HTTPException(status_code=400, detail="File name is invalid.")
    extension = Path(original_filename).suffix.lower()
    if extension not in _STUDIO_MIME_TYPES:
        raise HTTPException(status_code=400, detail="Only PDF, DOCX, TXT and Markdown files are supported.")
    claimed_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if claimed_type not in ALLOWED_MIME_TYPES.get(extension, set()):
        raise HTTPException(status_code=400, detail="File type or content is invalid.")

    text_upload = settings.STUDIO_TEXT_UPLOADS_ENABLED and extension in {".txt", ".md"}
    binary_upload = (settings.STUDIO_TEXT_UPLOADS_ENABLED and extension in {".pdf", ".docx"}
                     and isinstance(storage, StudioTextStorage))
    if settings.DOCUMENT_STORAGE_DISABLED and not (text_upload or binary_upload):
        raise HTTPException(status_code=503, detail="Document storage is temporarily unavailable.")
    limit = TEXT_LIMIT if text_upload else (PDF_LIMIT if extension == ".pdf" else BINARY_LIMIT) if binary_upload else MAX_FILE_BYTES
    temporary_path, total_bytes, file_hash = await _stage_and_validate(file, extension, limit)
    if text_upload:
        if not validate_text(temporary_path):
            temporary_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Use a nonempty UTF-8 text file up to 256 KB.")
        scanner = ValidatedTextScanner()
    elif binary_upload:
        scanner = ValidatedBinaryScanner(extension)
    if scanner is None:
        temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail="Malware scanning is unavailable.")

    suffix = uuid.uuid4().hex
    quarantine_key = f"quarantine/studio_{project.id}_v{version.version_number}_{suffix}{extension}"
    storage_key = f"studio/project_{project.id}/version_{version.version_number}/{suffix}{extension}"
    if text_upload or binary_upload:
        quarantine_key = "dbtext/quarantine/" + suffix
        if binary_upload and total_bytes > STORAGE_PART_SIZE:
            storage_key = "dbtext/parts/" + suffix + extension
        else:
            storage_key = ("dbtext/binary/" + suffix + extension if binary_upload else "dbtext/studio/" + suffix)
    try:
        try:
            storage.put_file(quarantine_key, temporary_path)
        except Exception as exc:
            logger.warning(
                "studio_document_quarantine_write_failed",
                extra={"event": "studio_document_quarantine_write_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(status_code=503, detail="Private document storage is temporarily unavailable.") from None

        try:
            scan_result = scanner.scan(temporary_path)
        except Exception as exc:
            _cleanup_key(storage, quarantine_key)
            logger.warning(
                "studio_document_scan_failed",
                extra={"event": "studio_document_scan_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(status_code=503, detail="Malware scanning is temporarily unavailable.") from None
        if scan_result.state != ScanState.CLEAN:
            _cleanup_key(storage, quarantine_key)
            if binary_upload:
                raise HTTPException(status_code=400, detail="Use a valid, unencrypted PDF or DOCX without active content or external links.")
            if scan_result.state == ScanState.INFECTED:
                raise HTTPException(status_code=400, detail="The uploaded file did not pass security scanning.")
            raise HTTPException(status_code=503, detail="Malware scanning is temporarily unavailable.")

        try:
            if binary_upload:
                storage.put_validated_binary(storage_key, temporary_path)
            else:
                storage.put_file(storage_key, temporary_path)
        except Exception as exc:
            _cleanup_key(storage, storage_key)
            _cleanup_key(storage, quarantine_key)
            logger.warning(
                "studio_document_promotion_failed",
                extra={"event": "studio_document_promotion_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(status_code=503, detail="Private document storage is temporarily unavailable.") from None

        document = StudioProjectDocument(
            project_id=project.id,
            version_id=version.id,
            uploaded_by_id=current_user.id,
            storage_key=storage_key,
            original_filename=original_filename,
            content_type=_STUDIO_MIME_TYPES[extension],
            size_bytes=total_bytes,
            sha256=file_hash,
            scan_status=ScanState.CLEAN.value,
            created_at=datetime.now(timezone.utc),
        )
        db.add(document)
        try:
            db.commit()
        except Exception as exc:
            db.rollback()
            _cleanup_key(storage, quarantine_key)
            # A failed connection can leave commit outcome ambiguous. Preserve
            # the private random key rather than risk deleting a referenced file.
            logger.warning(
                "studio_document_database_commit_failed",
                extra={"event": "studio_document_database_commit_failed", "exception_type": type(exc).__name__},
            )
            raise HTTPException(status_code=503, detail="The document upload could not be completed.") from None
        db.refresh(document)
        _cleanup_key(storage, quarantine_key)
        return _document_response(document, version.version_number)
    finally:
        temporary_path.unlink(missing_ok=True)


def _cleanup_key(storage: PrivateStorage, key: str) -> None:
    try:
        storage.delete(key)
    except Exception as exc:
        logger.warning(
            "studio_document_storage_cleanup_failed",
            extra={"event": "studio_document_storage_cleanup_failed", "exception_type": type(exc).__name__},
        )


@router.get(
    "/projects/{project_id}/versions/{version_id}/documents",
    response_model=list[StudioDocumentOut],
)
def list_version_documents(
    project_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    version = _version_for_project(db, project_id, version_id)
    documents = db.query(StudioProjectDocument).filter(
        StudioProjectDocument.project_id == project_id,
        StudioProjectDocument.version_id == version.id,
    ).order_by(StudioProjectDocument.created_at, StudioProjectDocument.id).all()
    return [_document_response(document, version.version_number) for document in documents]


@router.get(
    "/projects/{project_id}/versions/{version_id}/documents/{document_id}/download"
)
def download_version_document(
    project_id: int,
    version_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
    storage: PrivateStorage = Depends(get_studio_storage),
):
    _project_access(db, project_id, current_user)
    version = _version_for_project(db, project_id, version_id)
    document = db.query(StudioProjectDocument).filter(
        StudioProjectDocument.id == document_id,
        StudioProjectDocument.project_id == project_id,
        StudioProjectDocument.version_id == version.id,
        StudioProjectDocument.scan_status == ScanState.CLEAN.value,
    ).first()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        if not storage.exists(document.storage_key):
            raise HTTPException(status_code=404, detail="Document not found.")
        stream = storage.open_stream(document.storage_key)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(
            "studio_document_read_failed",
            extra={"event": "studio_document_read_failed", "exception_type": type(exc).__name__},
        )
        raise HTTPException(status_code=503, detail="Private document storage is temporarily unavailable.") from None
    encoded_name = quote(document.original_filename, safe="")
    return StreamingResponse(
        stream,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=\"document\"; filename*=UTF-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


def _extraction_response(run: StudioDocumentExtraction) -> StudioDocumentExtractionOut:
    document = run.document
    blocks = sorted(run.blocks, key=lambda block: block.block_order)
    return StudioDocumentExtractionOut(
        id=run.id,
        document_id=document.id,
        project_id=document.project_id,
        version_id=document.version_id,
        extractor_name=run.extractor_name,
        extractor_version=run.extractor_version,
        status=run.status,
        error_code=run.error_code,
        error_summary=run.error_summary,
        page_count=run.page_count,
        extracted_text=run.extracted_text,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        blocks=[
            StudioExtractionBlockOut(
                id=block.id,
                extraction_id=run.id,
                document_id=document.id,
                project_id=document.project_id,
                version_id=document.version_id,
                block_type=block.block_type,
                block_order=block.block_order,
                text=block.text,
                structured_content=json.loads(block.structured_content) if block.structured_content else None,
                page_number=block.page_number,
                section_reference=block.section_reference,
                source_start=block.source_start,
                source_end=block.source_end,
            )
            for block in blocks
        ],
    )


@router.post(
    "/projects/{project_id}/versions/{version_id}/documents/{document_id}/extract",
    response_model=StudioDocumentExtractionOut,
    status_code=status.HTTP_200_OK,
)
def extract_version_document(
    project_id: int,
    version_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
    storage: PrivateStorage = Depends(get_studio_storage),
):
    _project_access(db, project_id, current_user)
    version = _version_for_project(db, project_id, version_id)
    document = db.query(StudioProjectDocument).filter(
        StudioProjectDocument.id == document_id,
        StudioProjectDocument.project_id == project_id,
        StudioProjectDocument.version_id == version.id,
        StudioProjectDocument.scan_status == ScanState.CLEAN.value,
    ).first()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    latest = db.query(StudioDocumentExtraction).filter(
        StudioDocumentExtraction.document_id == document.id,
        StudioDocumentExtraction.extractor_name == EXTRACTOR_NAME,
        StudioDocumentExtraction.extractor_version == EXTRACTOR_VERSION,
        StudioDocumentExtraction.status.in_(("succeeded", "partial")),
    ).order_by(StudioDocumentExtraction.id.desc()).first()
    if latest is not None:
        return _extraction_response(latest)

    run = StudioDocumentExtraction(
        document_id=document.id,
        extractor_name=EXTRACTOR_NAME,
        extractor_version=EXTRACTOR_VERSION,
        status="processing",
        started_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    temporary = tempfile.NamedTemporaryFile(prefix="studio-extract-", delete=False)
    temporary_path = Path(temporary.name)
    digest = hashlib.sha256()
    total = 0
    try:
        with temporary:
            for chunk in storage.open_stream(document.storage_key):
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise ValueError("Stored document exceeds extraction size limit.")
                digest.update(chunk)
                temporary.write(chunk)
        if digest.hexdigest() != document.sha256 or total != document.size_bytes:
            raise ValueError("Stored document integrity check failed.")
        extension = Path(document.original_filename).suffix.lower()
        result = extract_file(temporary_path, extension)
        if not result.blocks:
            run.status = "failed"
            run.error_code = "no_extractable_text"
            run.error_summary = "No text could be extracted. Scanned PDFs require OCR, which is not enabled."
            run.extracted_text = ""
        else:
            run.status = "partial" if result.partial else "succeeded"
            run.page_count = result.page_count
            run.extracted_text = "\n\n".join(block.text for block in result.blocks if block.text)
            for order, block in enumerate(result.blocks):
                db.add(
                    StudioDocumentExtractionBlock(
                        extraction_id=run.id,
                        block_type=block.block_type,
                        block_order=order,
                        text=block.text,
                        structured_content=serialize_content(block.structured_content),
                        page_number=block.page_number,
                        section_reference=block.section_reference,
                        source_start=block.source_start,
                        source_end=block.source_end,
                    )
                )
        run.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(run)
        return _extraction_response(run)
    except Exception as exc:
        db.rollback()
        failed = db.query(StudioDocumentExtraction).filter(StudioDocumentExtraction.id == run.id).one()
        failed.status = "failed"
        failed.error_code = "document_parse_failed"
        failed.error_summary = "The document could not be parsed. Verify that the uploaded file is valid and try again."
        failed.completed_at = datetime.now(timezone.utc)
        db.commit()
        logger.warning(
            "studio_document_extraction_failed",
            extra={"event": "studio_document_extraction_failed", "exception_type": type(exc).__name__},
        )
        return _extraction_response(failed)
    finally:
        temporary_path.unlink(missing_ok=True)


@router.get(
    "/projects/{project_id}/versions/{version_id}/documents/{document_id}/extraction",
    response_model=StudioDocumentExtractionOut | None,
)
def get_version_document_extraction(
    project_id: int,
    version_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_studio_student),
):
    _project_access(db, project_id, current_user)
    version = _version_for_project(db, project_id, version_id)
    document = db.query(StudioProjectDocument).filter(
        StudioProjectDocument.id == document_id,
        StudioProjectDocument.project_id == project_id,
        StudioProjectDocument.version_id == version.id,
    ).first()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    run = db.query(StudioDocumentExtraction).filter(
        StudioDocumentExtraction.document_id == document.id
    ).order_by(StudioDocumentExtraction.id.desc()).first()
    return _extraction_response(run) if run is not None else None


# PDF uploads are split below the hosting platform's request-body limit.
PDF_CHUNK_SIZE = 2 * 1024 * 1024
PDF_UPLOAD_TTL = 30 * 60


class PdfUploadStart(BaseModel):
    filename: str = Field(min_length=5, max_length=255)
    size: int = Field(gt=0, le=PDF_LIMIT)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class PdfUploadFinish(BaseModel):
    token: str = Field(max_length=2048)


def _pdf_upload_claims(token, project_id, version_id, user_id):
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"],
                            options={"require": ["exp", "purpose", "uid", "pid", "vid", "id", "size", "sha256", "filename"]})
        if (claims["purpose"] != "studio-pdf-upload" or claims["uid"] != user_id
            or claims["pid"] != project_id or claims["vid"] != version_id):
            raise ValueError()
        return claims
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Upload session expired or invalid. Start again.") from None


def _pdf_upload_access(db, project_id, version_id, user):
    project, permission = _project_access(db, project_id, user)
    if permission == "viewer":
        raise HTTPException(status_code=403, detail="Project edit permission is required.")
    version = _version_for_project(db, project_id, version_id)
    if project.status != "active" or version.is_finalized:
        raise HTTPException(status_code=409, detail="This version cannot receive documents.")


def _pdf_chunk_key(claims, index):
    return f"dbtext/chunks/{claims['exp']:010d}/{claims['id']}/{index:02d}"


@router.post("/projects/{project_id}/versions/{version_id}/pdf-uploads")
def start_pdf_upload(project_id: int, version_id: int, payload: PdfUploadStart, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(require_studio_student),
                     rate_limit_store=Depends(get_rate_limit_store),
                     storage: PrivateStorage = Depends(get_studio_storage)):
    enforce_rate_limit(request, scope="studio-pdf-start", identity=str(user.id),
                       limit=settings.UPLOAD_USER_LIMIT, store=rate_limit_store)
    _pdf_upload_access(db, project_id, version_id, user)
    if not isinstance(storage, StudioTextStorage):
        raise HTTPException(status_code=503, detail="Private PDF storage is unavailable.")
    filename = payload.filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if (not filename.lower().endswith(".pdf") or not filename
        or any(ord(c) < 32 or ord(c) == 127 for c in filename)):
        raise HTTPException(status_code=400, detail="A valid PDF filename is required.")
    now = int(time.time())
    # Opportunistically remove abandoned sessions in bounded batches.
    prefix = "dbtext/chunks/"
    cutoff = f"{prefix}{now:010d}/"
    expired = db.query(StudioTextObject.storage_key).filter(
        StudioTextObject.storage_key >= prefix, StudioTextObject.storage_key < cutoff
    ).limit(100).all()
    if expired:
        db.query(StudioTextObject).filter(StudioTextObject.storage_key.in_([r[0] for r in expired])).delete(synchronize_session=False)
        db.commit()
    claims = {"purpose": "studio-pdf-upload", "uid": user.id, "pid": project_id, "vid": version_id,
              "id": uuid.uuid4().hex, "exp": now + PDF_UPLOAD_TTL, "size": payload.size,
              "sha256": payload.sha256, "filename": filename}
    token = jwt.encode(claims, settings.SECRET_KEY, algorithm="HS256")
    return {"token": token, "chunk_size": PDF_CHUNK_SIZE}


@router.post("/projects/{project_id}/versions/{version_id}/pdf-uploads/chunk")
async def put_pdf_chunk(project_id: int, version_id: int, token: str = Form(...),
                        index: int = Form(...), file: UploadFile = File(...),
                        db: Session = Depends(get_db), user: User = Depends(require_studio_student)):
    claims = _pdf_upload_claims(token, project_id, version_id, user.id)
    _pdf_upload_access(db, project_id, version_id, user)
    count = (claims["size"] + PDF_CHUNK_SIZE - 1) // PDF_CHUNK_SIZE
    if index < 0 or index >= count:
        raise HTTPException(status_code=400, detail="Invalid chunk number.")
    expected = min(PDF_CHUNK_SIZE, claims["size"] - index * PDF_CHUNK_SIZE)
    try:
        content = await file.read(expected + 1)
    finally:
        await file.close()
    if len(content) != expected:
        raise HTTPException(status_code=400, detail="Invalid chunk size.")
    key = _pdf_chunk_key(claims, index)
    existing = db.get(StudioTextObject, key)
    if existing is not None:
        if existing.content != content:
            raise HTTPException(status_code=409, detail="Chunk already exists with different content.")
    else:
        db.add(StudioTextObject(storage_key=key, content=content))
        db.commit()
    return {"received": index}


@router.post("/projects/{project_id}/versions/{version_id}/pdf-uploads/finish",
             response_model=StudioDocumentOut, status_code=201)
async def finish_pdf_upload(project_id: int, version_id: int, payload: PdfUploadFinish, request: Request,
                            db: Session = Depends(get_db), user: User = Depends(require_studio_student),
                            storage: PrivateStorage = Depends(get_studio_storage),
                            scanner=Depends(get_scanner),
                            rate_limit_store=Depends(get_rate_limit_store)):
    claims = _pdf_upload_claims(payload.token, project_id, version_id, user.id)
    _pdf_upload_access(db, project_id, version_id, user)
    if not isinstance(storage, StudioTextStorage):
        raise HTTPException(status_code=503, detail="Private PDF storage is unavailable.")
    count = (claims["size"] + PDF_CHUNK_SIZE - 1) // PDF_CHUNK_SIZE
    keys = [_pdf_chunk_key(claims, index) for index in range(count)]
    with tempfile.TemporaryFile() as assembled:
        digest = hashlib.sha256()
        for key in keys:
            chunk = db.get(StudioTextObject, key)
            if chunk is None:
                raise HTTPException(status_code=409, detail="A PDF chunk is missing. Upload again.")
            digest.update(chunk.content)
            assembled.write(chunk.content)
        if assembled.tell() != claims["size"] or digest.hexdigest() != claims["sha256"]:
            raise HTTPException(status_code=400, detail="PDF integrity check failed.")
        assembled.seek(0)
        upload = UploadFile(file=assembled, filename=claims["filename"],
                            headers=Headers({"content-type": "application/pdf"}))
        result = await upload_project_document(project_id, version_id, request, upload, db, user,
                                               rate_limit_store, storage, scanner)
    db.query(StudioTextObject).filter(StudioTextObject.storage_key.in_(keys)).delete(synchronize_session=False)
    db.commit()
    return result
