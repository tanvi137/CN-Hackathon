"""Bounded structural checks for private Studio PDF and DOCX uploads.

These checks reject common active content. They do not replace antivirus scanning.
"""
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

BINARY_LIMIT = 1024 * 1024
PDF_LIMIT = 15 * 1024 * 1024
FORBIDDEN_PDF_KEYS = {
    "/JS", "/JavaScript", "/OpenAction", "/AA", "/Launch", "/EmbeddedFiles",
    "/EmbeddedFile", "/RichMedia", "/XFA", "/AcroForm", "/SubmitForm",
    "/ImportData", "/GoToR", "/URI",
}


def validate_binary(path: Path, extension: str) -> bool:
    if not 0 < path.stat().st_size <= (PDF_LIMIT if extension == ".pdf" else BINARY_LIMIT):
        return False
    try:
        if extension == ".pdf":
            reader = PdfReader(str(path), strict=True)
            if reader.is_encrypted or len(reader.pages) > 100 or not reader.pages:
                return False
            seen = set()
            budget = [20000]

            def inspect(obj, depth=0):
                budget[0] -= 1
                if depth > 40 or budget[0] < 0:
                    raise ValueError("PDF structure exceeds limits")
                if isinstance(obj, IndirectObject):
                    identity = (obj.idnum, obj.generation)
                    if identity in seen:
                        return
                    seen.add(identity)
                    obj = obj.get_object()
                if isinstance(obj, DictionaryObject):
                    if FORBIDDEN_PDF_KEYS.intersection(obj.keys()):
                        raise ValueError("Active PDF content")
                    for value in obj.values():
                        inspect(value, depth + 1)
                elif isinstance(obj, ArrayObject):
                    for value in obj:
                        inspect(value, depth + 1)

            inspect(reader.trailer)
            return True
        if extension == ".docx":
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                names = [entry.filename for entry in entries]
                if (len(entries) > 500 or len(names) != len(set(names))
                    or sum(entry.file_size for entry in entries) > 8 * 1024 * 1024
                    or "[Content_Types].xml" not in names or "word/document.xml" not in names):
                    return False
                for entry in entries:
                    name = entry.filename
                    lower = name.lower()
                    if (name.startswith("/") or "\\" in name or ".." in Path(name).parts
                        or entry.flag_bits & 1 or any(part in lower for part in
                        ("vbaproject", "/embeddings/", "/activex/", "altchunk"))):
                        return False
                    if lower.endswith((".xml", ".rels")):
                        data = archive.read(entry)
                        if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
                            return False
                        root = ET.fromstring(data)
                        if any(node.attrib.get("TargetMode", "").lower() == "external"
                               for node in root.iter()):
                            return False
                return archive.testzip() is None
    except Exception:
        return False
    return False
