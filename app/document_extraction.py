"""Deterministic, local extraction for supported Studio project documents."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import zipfile
import xml.etree.ElementTree as ET

from pypdf import PdfReader


EXTRACTOR_NAME = "project-studio-local"
EXTRACTOR_VERSION = "1"
MAX_DOCX_ENTRIES = 1000
MAX_DOCX_UNCOMPRESSED_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class ContentBlock:
    block_type: str
    text: str | None
    structured_content: dict | list | None = None
    page_number: int | None = None
    section_reference: str | None = None
    source_start: int | None = None
    source_end: int | None = None


@dataclass(frozen=True)
class ExtractionResult:
    blocks: list[ContentBlock]
    page_count: int | None = None
    partial: bool = False


def _markdown_links(text: str) -> list[dict[str, str]]:
    return [{"label": match.group(1), "url": match.group(2)} for match in re.finditer(r"\[([^\]]+)\]\(([^\s)]+)(?:\s+[^)]*)?\)", text)]


def extract_markdown(source: str) -> ExtractionResult:
    """Parse Markdown block structure while retaining character source offsets."""
    blocks: list[ContentBlock] = []
    lines = source.splitlines(keepends=True)
    offsets: list[int] = []
    cursor = 0
    for line in lines:
        offsets.append(cursor)
        cursor += len(line)
    section: str | None = None

    def emit(kind: str, start: int, end_line: int, text: str, structured=None):
        start_offset = offsets[start]
        end_offset = offsets[end_line] + len(lines[end_line])
        blocks.append(ContentBlock(kind, text, structured, section_reference=section, source_start=start_offset, source_end=end_offset))

    index = 0
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        if not stripped:
            index += 1
            continue
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", raw.rstrip("\r\n"))
        if heading:
            section = heading.group(2).strip()
            emit("heading", index, index, section, {"level": len(heading.group(1))})
            index += 1
            continue
        fence = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", raw.rstrip("\r\n"))
        if fence:
            marker = fence.group(1)
            language = fence.group(2).strip() or None
            start = index
            content = []
            index += 1
            while index < len(lines) and not re.match(rf"^\s{{0,3}}{re.escape(marker[0])}{{{len(marker)},}}\s*$", lines[index].rstrip("\r\n")):
                content.append(lines[index].rstrip("\r\n"))
                index += 1
            if index == len(lines):
                raise ValueError("Markdown code fence is not closed.")
            emit("code", start, index, "\n".join(content), {"language": language} if language else {})
            index += 1
            continue
        if re.match(r"^\s{0,3}>\s?", raw):
            start = index
            quote_lines = []
            while index < len(lines) and re.match(r"^\s{0,3}>\s?", lines[index]):
                quote_lines.append(re.sub(r"^\s{0,3}>\s?", "", lines[index]).rstrip("\r\n"))
                index += 1
            text = "\n".join(quote_lines)
            emit("blockquote", start, index - 1, text, {"links": _markdown_links(text)} or None)
            continue
        if index + 1 < len(lines) and "|" in raw and re.match(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", lines[index + 1].rstrip("\r\n")):
            start = index
            table_lines = [raw.rstrip("\r\n")]
            index += 2
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                table_lines.append(lines[index].rstrip("\r\n"))
                index += 1
            rows = [[cell.strip() for cell in row.strip().strip("|").split("|")] for row in table_lines]
            emit("table", start, index - 1, "\n".join(table_lines), {"rows": [rows[0], *rows[1:]]})
            continue
        list_match = re.match(r"^\s{0,3}((?:[-+*])|(?:\d+[.)]))\s+(.+)$", raw.rstrip("\r\n"))
        if list_match:
            start = index
            ordered = list_match.group(1)[0].isdigit()
            items = []
            while index < len(lines):
                match = re.match(r"^\s{0,3}((?:[-+*])|(?:\d+[.)]))\s+(.+)$", lines[index].rstrip("\r\n"))
                if not match or match.group(1)[0].isdigit() != ordered:
                    break
                items.append(match.group(2).strip())
                index += 1
            text = "\n".join(items)
            emit("ordered_list" if ordered else "unordered_list", start, index - 1, text, {"items": items})
            continue

        start = index
        paragraph_lines = []
        while index < len(lines) and lines[index].strip():
            if index > start and (
                re.match(r"^\s{0,3}(#{1,6})\s+", lines[index])
                or re.match(r"^\s{0,3}(`{3,}|~{3,})", lines[index])
                or re.match(r"^\s{0,3}>", lines[index])
                or re.match(r"^\s{0,3}((?:[-+*])|(?:\d+[.)]))\s+", lines[index])
            ):
                break
            paragraph_lines.append(lines[index].rstrip("\r\n"))
            index += 1
        text = "\n".join(paragraph_lines)
        links = _markdown_links(text)
        emit("paragraph", start, index - 1, text, {"links": links} if links else None)
        for link in links:
            blocks.append(ContentBlock("link", link["label"], link, section_reference=section))

    return ExtractionResult(blocks)


def _xml_text(element: ET.Element, namespace: dict[str, str]) -> str:
    return "".join(node.text or "" for node in element.iter() if node.tag in {f"{{{namespace['w']}}}t", f"{{{namespace['w']}}}delText"})


def extract_docx(path: Path) -> ExtractionResult:
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_DOCX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise ValueError("DOCX archive exceeds safe extraction limits.")
        names = {entry.filename for entry in entries}
        if "word/document.xml" not in names or "[Content_Types].xml" not in names:
            raise ValueError("DOCX document structure is missing.")
        if archive.testzip() is not None:
            raise ValueError("DOCX archive integrity check failed.")
        root = ET.fromstring(archive.read("word/document.xml"))

    blocks: list[ContentBlock] = []
    section = None
    body = root.find(".//w:body", namespace)
    if body is None:
        raise ValueError("DOCX body is missing.")
    for child in body:
        if child.tag == f"{{{namespace['w']}}}p":
            text = _xml_text(child, namespace).strip()
            if not text:
                continue
            style = child.find("./w:pPr/w:pStyle", namespace)
            style_name = style.attrib.get(f"{{{namespace['w']}}}val", "") if style is not None else ""
            if style_name.lower().startswith("heading"):
                section = text
                level_match = re.search(r"(\d+)$", style_name)
                blocks.append(ContentBlock("heading", text, {"level": int(level_match.group(1)) if level_match else None}, section_reference=section))
            else:
                blocks.append(ContentBlock("paragraph", text, section_reference=section))
        elif child.tag == f"{{{namespace['w']}}}tbl":
            rows = []
            for row in child.findall("./w:tr", namespace):
                rows.append([_xml_text(cell, namespace).strip() for cell in row.findall("./w:tc", namespace)])
            if rows:
                blocks.append(ContentBlock("table", "\n".join(" | ".join(row) for row in rows), {"rows": rows}, section_reference=section))
    return ExtractionResult(blocks)


def extract_plain_text(source: str) -> ExtractionResult:
    blocks: list[ContentBlock] = []
    for match in re.finditer(r"\S(?:.*?\S)?(?=(?:\r?\n){2,}|\Z)", source, flags=re.DOTALL):
        blocks.append(ContentBlock("paragraph", match.group(0), source_start=match.start(), source_end=match.end()))
    return ExtractionResult(blocks)


def extract_pdf(path: Path) -> ExtractionResult:
    reader = PdfReader(str(path), strict=True)
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are unsupported.")
    blocks: list[ContentBlock] = []
    failed_pages = 0
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            failed_pages += 1
            continue
        if text:
            blocks.append(ContentBlock("page", text, page_number=page_number))
    return ExtractionResult(blocks, page_count=len(reader.pages), partial=failed_pages > 0)


def extract_file(path: Path, extension: str) -> ExtractionResult:
    extension = extension.lower()
    if extension == ".pdf":
        return extract_pdf(path)
    if extension == ".docx":
        return extract_docx(path)
    if extension in {".txt", ".md"}:
        source = path.read_text(encoding="utf-8")
        return extract_markdown(source) if extension == ".md" else extract_plain_text(source)
    raise ValueError("Unsupported document format.")


def serialize_content(value: dict | list | None) -> str | None:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) if value is not None else None
