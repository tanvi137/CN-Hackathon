from io import BytesIO
from pathlib import Path
import zipfile
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.auth import hash_password
from app.database import Base, get_db
from app.main import app
from app.malware import ScanResult, ScanState, get_scanner
from app.models import StudioProjectDocument, StudioProjectMember, StudioProjectVersion, User
from app.rate_limiting import get_rate_limit_store
from app.routers.submissions import get_document_storage
from app.routers.studio_documents import get_studio_storage
from app.storage import LocalPrivateStorage


class FakeStudioScanner:
    def __init__(self, state=ScanState.CLEAN):
        self.state = state

    def scan(self, _path):
        return ScanResult(self.state)


def _docx_bytes():
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>WP4 test</w:t></w:r></w:p></w:body></w:document>',
        )
    return output.getvalue()


def _pdf_with_text(text="PDF WP5 evidence"):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
    })
    page[NameObject("/Contents")] = writer._add_object(DecodedStreamObject())
    page["/Contents"].get_object().set_data(
        f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
    )
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def document_api(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'studio_documents.sqlite'}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    storage = LocalPrivateStorage(tmp_path / "private-storage")
    scanner = FakeStudioScanner()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_rate_limit_store] = lambda: None
    app.dependency_overrides[get_document_storage] = lambda: storage
    app.dependency_overrides[get_studio_storage] = lambda: storage
    app.dependency_overrides[get_scanner] = lambda: scanner
    client = TestClient(app)
    yield client, TestSession, storage, scanner
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_rate_limit_store, None)
    app.dependency_overrides.pop(get_document_storage, None)
    app.dependency_overrides.pop(get_studio_storage, None)
    app.dependency_overrides.pop(get_scanner, None)
    engine.dispose()


def _register(client, email):
    response = client.post(
        "/api/auth/register",
        json={"full_name": "WP4 Student", "email": email, "password": "wp4-test-password"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _headers(user):
    return {"Authorization": f"Bearer {user['access_token']}"}


def _project_payload():
    return {
        "title": "Versioned Habitat Monitor",
        "category": "Education",
        "academic_level": "undergraduate_year_2",
        "academic_period": {"year_label": "2025-2026", "semester_or_term": "Spring"},
        "domain": "Environmental science",
        "project_type": "Applied research prototype",
        "problem_statement": "Field teams need a safe and reliable habitat record.",
        "objectives": [{"text": "Record habitat observations", "success_criteria": ["Export a report"]}],
        "proposed_solution": "A small mobile-first field record system.",
        "technical_approach": "A web application with offline-friendly forms.",
        "constraints": ["Limited connectivity"],
        "evaluation_expectations": ["Test with field users"],
        "additional_context": {"team_size": "Individual"},
    }


def _create_project(client, owner):
    response = client.post("/api/studio/projects", json=_project_payload(), headers=_headers(owner))
    assert response.status_code == 201, response.text
    return response.json()


def _create_version(client, owner, project_id, summary="First snapshot"):
    response = client.post(
        f"/api/studio/projects/{project_id}/versions",
        json={"change_summary": summary},
        headers=_headers(owner),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, owner, project_id, version_id, filename, content, mime):
    return client.post(
        f"/api/studio/projects/{project_id}/versions/{version_id}/documents",
        headers=_headers(owner),
        files={"file": (filename, content, mime)},
    )


@pytest.mark.parametrize(
    ("filename", "content", "mime"),
    [
        ("brief.pdf", b"%PDF-1.7\nWP4 test body\n%%EOF\n", "application/pdf"),
        (
            "spec.docx",
            _docx_bytes(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("notes.txt", b"UTF-8 field notes\n", "text/plain"),
        ("design.md", b"# Design\n\n- First item\n", "text/markdown"),
    ],
)
def test_uploads_supported_formats_preserve_original_and_metadata(document_api, filename, content, mime):
    client, TestSession, storage, _ = document_api
    owner = _register(client, f"upload-{Path(filename).stem}@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    uploaded = _upload(client, owner, project_id, version["id"], filename, content, mime)
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["original_filename"] == filename
    assert document["scan_status"] == "clean"
    assert document["sha256"]
    assert document["evidence_locator"].endswith(f"documents/{document['id']}?sha256={document['sha256']}")
    with TestSession() as db:
        stored_document = db.query(StudioProjectDocument).filter_by(id=document["id"]).one()
        assert storage.exists(stored_document.storage_key)
    downloaded = client.get(
        f"/api/studio/projects/{project_id}/versions/{version['id']}/documents/{document['id']}/download",
        headers=_headers(owner),
    )
    assert downloaded.status_code == 200
    assert downloaded.content == content
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    ("filename", "content", "mime"),
    [
        ("unsupported.exe", b"binary", "application/octet-stream"),
        ("wrong.txt", b"not a PDF", "application/pdf"),
        ("broken.pdf", b"%PDF-1.7 but no eof", "application/pdf"),
        ("broken.docx", b"PK\x03\x04not a zip document", "application/zip"),
        ("invalid.md", b"\xff\x00", "text/markdown"),
    ],
)
def test_upload_rejects_invalid_extension_mime_and_content(document_api, filename, content, mime):
    client, _, _, _ = document_api
    owner = _register(client, f"invalid-{Path(filename).stem}@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    response = _upload(client, owner, project_id, version["id"], filename, content, mime)
    assert response.status_code == 400


def test_upload_rejects_oversized_and_malware_files(document_api):
    client, TestSession, storage, scanner = document_api
    owner = _register(client, "oversized@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    oversized = _upload(
        client, owner, project_id, version["id"], "large.txt", b"x" * (15 * 1024 * 1024 + 1), "text/plain"
    )
    assert oversized.status_code == 400

    scanner.state = ScanState.INFECTED
    infected = _upload(
        client, owner, project_id, version["id"], "infected.pdf", _pdf_with_text(), "application/pdf"
    )
    assert infected.status_code == 400
    with TestSession() as db:
        assert db.query(StudioProjectDocument).filter_by(project_id=project_id).count() == 0
    quarantine_directory = storage.root / "quarantine"
    assert not quarantine_directory.exists() or not list(quarantine_directory.glob("studio_*"))


def test_version_snapshot_is_immutable_and_documents_are_version_specific(document_api):
    client, TestSession, _, _ = document_api
    owner = _register(client, "version-owner@example.com")
    project = _create_project(client, owner)
    first = _create_version(client, owner, project["id"], "Initial context")
    first_file = _upload(
        client, owner, project["id"], first["id"], "initial.md", b"# Initial\n", "text/markdown"
    ).json()
    finalized = client.post(
        f"/api/studio/projects/{project['id']}/versions/{first['id']}/finalize", headers=_headers(owner)
    )
    assert finalized.status_code == 200
    assert finalized.json()["is_finalized"] is True
    assert finalized.json()["finalized_at"]
    locked_upload = _upload(
        client, owner, project["id"], first["id"], "late.md", b"# Late\n", "text/markdown"
    )
    assert locked_upload.status_code == 409

    updated = client.patch(
        f"/api/studio/projects/{project['id']}",
        json={
            "title": "Updated Habitat Monitor",
            "academic_level": "masters",
            "domain": "Ecology",
            "constraints": ["Updated constraint"],
        },
        headers=_headers(owner),
    )
    assert updated.status_code == 200
    second = _create_version(client, owner, project["id"], "Context revision")
    assert second["version_number"] == first["version_number"] + 1
    assert second["title"] == "Updated Habitat Monitor"
    assert second["academic_level"] == "masters"
    assert second["academic_period"] == {"year_label": "2025-2026", "semester_or_term": "Spring"}
    assert second["domain"] == "Ecology"
    assert second["project_type"] == "Applied research prototype"
    assert second["objectives"] == first["objectives"]
    assert second["proposed_solution"] == first["proposed_solution"]
    assert second["technical_approach"] == first["technical_approach"]
    assert second["evaluation_expectations"] == first["evaluation_expectations"]
    assert second["additional_context"] == first["additional_context"]
    assert first["title"] == "Versioned Habitat Monitor"
    assert first["academic_level"] == "undergraduate_year_2"
    assert first["constraints"] == ["Limited connectivity"]

    first_documents = client.get(
        f"/api/studio/projects/{project['id']}/versions/{first['id']}/documents", headers=_headers(owner)
    )
    second_documents = client.get(
        f"/api/studio/projects/{project['id']}/versions/{second['id']}/documents", headers=_headers(owner)
    )
    assert [item["id"] for item in first_documents.json()] == [first_file["id"]]
    assert second_documents.json() == []
    with TestSession() as db:
        row = db.query(StudioProjectVersion).filter_by(id=first["id"]).one()
        assert row.is_finalized is True
        assert row.title == "Versioned Habitat Monitor"


def test_version_and_document_access_enforces_project_permissions(document_api):
    client, TestSession, _, _ = document_api
    owner = _register(client, "version-access-owner@example.com")
    editor = _register(client, "version-access-editor@example.com")
    viewer = _register(client, "version-access-viewer@example.com")
    outsider = _register(client, "version-access-outsider@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    uploaded = _upload(
        client, owner, project_id, version["id"], "private.md", b"# Private\n", "text/markdown"
    ).json()
    with TestSession() as db:
        db.add(StudioProjectMember(
            project_id=project_id,
            user_id=editor["user"]["id"],
            permission="editor",
            status="active",
            invited_by_id=owner["user"]["id"],
        ))
        db.add(StudioProjectMember(
            project_id=project_id,
            user_id=viewer["user"]["id"],
            permission="viewer",
            status="active",
            invited_by_id=owner["user"]["id"],
        ))
        db.commit()

    version_url = f"/api/studio/projects/{project_id}/versions/{version['id']}"
    download_url = f"{version_url}/documents/{uploaded['id']}/download"
    assert client.get(version_url, headers=_headers(viewer)).status_code == 200
    assert client.get(download_url, headers=_headers(viewer)).status_code == 200
    editor_upload = client.post(
        f"{version_url}/documents",
        headers=_headers(editor),
        files={"file": ("editor.md", b"# Editor upload\n", "text/markdown")},
    )
    assert editor_upload.status_code == 201, editor_upload.text
    assert client.post(
        f"{version_url}/documents",
        headers=_headers(viewer),
        files={"file": ("viewer.md", b"# No\n", "text/markdown")},
    ).status_code == 403
    assert client.get(version_url, headers=_headers(outsider)).status_code == 404
    assert client.get(download_url, headers=_headers(outsider)).status_code == 404
    assert client.get(
        f"{version_url}/documents/{editor_upload.json()['id']}/download", headers=_headers(owner)
    ).status_code == 200
    assert client.get(
        f"/api/studio/projects/{project_id + 999}/versions/{version['id']}", headers=_headers(owner)
    ).status_code == 404


def test_cannot_create_second_draft_and_version_history_is_readable(document_api):
    client, _, _, _ = document_api
    owner = _register(client, "draft-owner@example.com")
    project_id = _create_project(client, owner)["id"]
    first = _create_version(client, owner, project_id)
    blocked = client.post(
        f"/api/studio/projects/{project_id}/versions", json={}, headers=_headers(owner)
    )
    assert blocked.status_code == 409
    history = client.get(f"/api/studio/projects/{project_id}/versions", headers=_headers(owner))
    assert history.status_code == 200
    assert [item["id"] for item in history.json()] == [first["id"]]


@pytest.mark.parametrize(
    ("filename", "content", "mime", "expected_block"),
    [
        ("evidence.pdf", _pdf_with_text(), "application/pdf", "page"),
        (
            "evidence.docx",
            _docx_bytes(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "paragraph",
        ),
        ("evidence.txt", b"First paragraph.\n\nSecond paragraph.", "text/plain", "paragraph"),
        ("evidence.md", b"# Methods\n\nA paragraph with [source](https://example.test).\n\n- one\n- two\n\n> quoted\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```py\nprint(1)\n```\n", "text/markdown", "heading"),
    ],
)
def test_extracts_supported_formats_and_preserves_traceability(document_api, filename, content, mime, expected_block):
    client, _, _, _ = document_api
    owner = _register(client, f"extract-{Path(filename).stem}@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    uploaded = _upload(client, owner, project_id, version["id"], filename, content, mime)
    assert uploaded.status_code == 201, uploaded.text
    document_id = uploaded.json()["id"]
    url = f"/api/studio/projects/{project_id}/versions/{version['id']}/documents/{document_id}"
    extraction = client.post(f"{url}/extract", headers=_headers(owner))
    assert extraction.status_code == 200, extraction.text
    result = extraction.json()
    assert result["status"] == "succeeded"
    assert result["document_id"] == document_id
    assert result["project_id"] == project_id
    assert result["version_id"] == version["id"]
    assert result["blocks"]
    assert result["blocks"][0]["block_type"] == expected_block
    assert [block["block_order"] for block in result["blocks"]] == list(range(len(result["blocks"])))
    if filename.endswith(".pdf"):
        assert result["page_count"] == 1
        assert result["blocks"][0]["page_number"] == 1
        assert "PDF WP5 evidence" in result["extracted_text"]
    if filename.endswith(".md"):
        kinds = {block["block_type"] for block in result["blocks"]}
        assert {"heading", "paragraph", "unordered_list", "table", "code", "blockquote", "link"}.issubset(kinds)
        assert result["blocks"][0]["section_reference"] == "Methods"
        assert result["blocks"][0]["source_start"] == 0
        assert result["blocks"][0]["source_end"] > result["blocks"][0]["source_start"]
    fetched = client.get(f"{url}/extraction", headers=_headers(owner))
    assert fetched.status_code == 200
    assert fetched.json()["id"] == result["id"]
    assert client.post(f"{url}/extract", headers=_headers(owner)).json()["id"] == result["id"]


def test_empty_scanned_pdf_and_tampered_storage_fail_safely(document_api):
    client, _, storage, _ = document_api
    owner = _register(client, "empty-pdf@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    content = _pdf_with_text()
    uploaded = _upload(client, owner, project_id, version["id"], "scanned.pdf", content, "application/pdf").json()
    # Replace only this test document's private object to model post-upload corruption.
    with document_api[1]() as db:
        stored = db.query(StudioProjectDocument).filter_by(id=uploaded["id"]).one()
        storage._path(stored.storage_key).write_bytes(b"tampered")
    url = f"/api/studio/projects/{project_id}/versions/{version['id']}/documents/{uploaded['id']}/extract"
    failed = client.post(url, headers=_headers(owner))
    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    assert failed.json()["error_code"] == "document_parse_failed"

    assert client.post(
        f"/api/studio/projects/{project_id}/versions/{version['id']}/finalize", headers=_headers(owner)
    ).status_code == 200
    empty_version = client.post(
        f"/api/studio/projects/{project_id}/versions", json={}, headers=_headers(owner)
    ).json()
    empty_pdf = _upload(client, owner, project_id, empty_version["id"], "blank.pdf", _pdf_with_text(text=""), "application/pdf").json()
    # A syntactically valid PDF with no usable text is reported explicitly (OCR is deferred).
    empty_result = client.post(
        f"/api/studio/projects/{project_id}/versions/{empty_version['id']}/documents/{empty_pdf['id']}/extract",
        headers=_headers(owner),
    ).json()
    assert empty_result["status"] == "failed"
    assert empty_result["error_code"] == "no_extractable_text"


def test_extraction_is_version_scoped_and_private(document_api):
    client, _, _, _ = document_api
    owner = _register(client, "extract-private-owner@example.com")
    outsider = _register(client, "extract-private-outsider@example.com")
    project_id = _create_project(client, owner)["id"]
    version = _create_version(client, owner, project_id)
    document = _upload(client, owner, project_id, version["id"], "private.txt", b"Evidence text", "text/plain").json()
    base = f"/api/studio/projects/{project_id}/versions/{version['id']}/documents/{document['id']}"
    assert client.post(f"{base}/extract", headers=_headers(outsider)).status_code == 404
    assert client.get(f"{base}/extraction", headers=_headers(outsider)).status_code == 404
    assert client.post(
        f"/api/studio/projects/{project_id}/versions/{version['id'] + 999}/documents/{document['id']}/extract",
        headers=_headers(owner),
    ).status_code == 404



@pytest.mark.parametrize(("filename", "content", "mime"), [
    ("brief.pdf", _pdf_with_text(), "application/pdf"),
    ("spec.docx", _docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
])
def test_private_database_binary_upload(document_api, monkeypatch, filename, content, mime):
    from fastapi import Depends
    from app.config import settings
    from app.routers.studio_documents import get_studio_storage
    from app.studio_text_storage import StudioTextStorage

    client, sessions, _, _ = document_api
    monkeypatch.setattr(settings, "DOCUMENT_STORAGE_DISABLED", True)
    monkeypatch.setattr(settings, "STUDIO_TEXT_UPLOADS_ENABLED", True)

    def private_storage(db=Depends(get_db)):
        return StudioTextStorage(db)

    app.dependency_overrides[get_studio_storage] = private_storage
    try:
        owner = _register(client, f"binary-{filename.split('.')[0]}@example.com")
        project_id = _create_project(client, owner)["id"]
        version = _create_version(client, owner, project_id)
        response = _upload(client, owner, project_id, version["id"], filename, content, mime)
        assert response.status_code == 201, response.text
        document_id = response.json()["id"]
        url = f"/api/studio/projects/{project_id}/versions/{version['id']}/documents/{document_id}"
        assert client.get(url + "/download", headers=_headers(owner)).content == content
        extraction = client.post(url + "/extract", headers=_headers(owner))
        assert extraction.status_code == 200, extraction.text
        assert extraction.json()["status"] == "succeeded"
    finally:
        app.dependency_overrides.pop(get_studio_storage, None)


def test_chunked_pdf_upload_and_integrity(document_api, monkeypatch):
    import hashlib
    from fastapi import Depends
    from app.config import settings
    from app.routers.studio_documents import get_studio_storage, PDF_CHUNK_SIZE
    from app.studio_text_storage import StudioTextStorage

    client, sessions, _, _ = document_api
    monkeypatch.setattr(settings, "DOCUMENT_STORAGE_DISABLED", True)
    monkeypatch.setattr(settings, "STUDIO_TEXT_UPLOADS_ENABLED", True)

    def private_storage(db=Depends(get_db)):
        return StudioTextStorage(db)

    app.dependency_overrides[get_studio_storage] = private_storage
    try:
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.add_metadata({"/Title": "x" * (PDF_CHUNK_SIZE + 100)})
        out = BytesIO()
        writer.write(out)
        content = out.getvalue()
        owner = _register(client, "chunk-owner@example.com")
        project_id = _create_project(client, owner)["id"]
        version = _create_version(client, owner, project_id)
        base = f"/api/studio/projects/{project_id}/versions/{version['id']}/pdf-uploads"
        started = client.post(base, headers=_headers(owner), json={
            "filename": "large.pdf", "size": len(content), "sha256": hashlib.sha256(content).hexdigest()
        })
        assert started.status_code == 200, started.text
        session = started.json()
        token = session["token"]
        assert client.post(base + "/finish", headers=_headers(owner), json={"token": token}).status_code == 409
        for index, offset in enumerate(range(0, len(content), PDF_CHUNK_SIZE)):
            data = {"token": token, "index": str(index)}
            files = {"file": ("chunk", content[offset:offset + PDF_CHUNK_SIZE])}
            for _ in range(2):
                response = client.post(base + "/chunk", headers=_headers(owner), data=data, files=files)
                assert response.status_code == 200, response.text
        finished = client.post(base + "/finish", headers=_headers(owner), json={"token": token})
        assert finished.status_code == 201, finished.text
        doc_id = finished.json()["id"]
        url = f"/api/studio/projects/{project_id}/versions/{version['id']}/documents/{doc_id}/download"
        assert client.get(url, headers=_headers(owner)).content == content
        from app.models import StudioTextObject
        with sessions() as db:
            assert db.query(StudioTextObject).filter(StudioTextObject.storage_key.like("dbtext/chunks/%")).count() == 0
    finally:
        app.dependency_overrides.pop(get_studio_storage, None)


def test_pdf_upload_size_limit(document_api, monkeypatch):
    from fastapi import Depends
    from app.config import settings
    from app.routers.studio_documents import get_studio_storage, PDF_LIMIT
    from app.studio_text_storage import StudioTextStorage

    client, _, _, _ = document_api
    monkeypatch.setattr(settings, "STUDIO_TEXT_UPLOADS_ENABLED", True)
    app.dependency_overrides[get_studio_storage] = lambda db=Depends(get_db): StudioTextStorage(db)
    try:
        owner = _register(client, "chunk-limit@example.com")
        project_id = _create_project(client, owner)["id"]
        version = _create_version(client, owner, project_id)
        url = f"/api/studio/projects/{project_id}/versions/{version['id']}/pdf-uploads"
        payload = {"filename": "large.pdf", "size": PDF_LIMIT, "sha256": "a" * 64}
        assert client.post(url, headers=_headers(owner), json=payload).status_code == 200
        payload["size"] += 1
        assert client.post(url, headers=_headers(owner), json=payload).status_code == 422
    finally:
        app.dependency_overrides.pop(get_studio_storage, None)
