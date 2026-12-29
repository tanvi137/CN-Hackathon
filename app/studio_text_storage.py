"""Private database storage for bounded, validated UTF-8 Studio documents."""
from pathlib import Path
import unicodedata

from sqlalchemy.orm import Session

from app.models import StudioTextObject
from app.studio_binary_validation import validate_binary

TEXT_LIMIT = 256 * 1024
PREFIX = "dbtext/"


def validate_text(path: Path) -> bool:
    if not 0 < path.stat().st_size <= TEXT_LIMIT:
        return False
    try:
        text = path.read_bytes().decode("utf-8", errors="strict")
    except (OSError, UnicodeDecodeError):
        return False
    # Reject binary controls, format controls and surrogate code points.
    return bool(text.strip()) and all(
        ord(char) in (9, 10, 13) or not unicodedata.category(char).startswith("C")
        for char in text
    )


class StudioTextStorage:
    def __init__(self, db: Session, fallback=None):
        self.db = db
        self.fallback = fallback

    def _object(self, key):
        return self.db.get(StudioTextObject, key)

    def put_file(self, key, source_path):
        if not key.startswith(PREFIX):
            if self.fallback is None:
                raise RuntimeError("Private storage unavailable")
            return self.fallback.put_file(key, source_path)
        if key.startswith(PREFIX + "quarantine/"):
            return
        if key.startswith(PREFIX + "binary/"):
            if not validate_binary(source_path, Path(key).suffix):
                raise ValueError("Invalid binary document")
        elif not validate_text(source_path):
            raise ValueError("Invalid text document")
        # Text is validated in a private temporary file before storage.
        # Quarantine bytes do not need a second persistent database object.
        self.db.add(StudioTextObject(storage_key=key, content=source_path.read_bytes()))
        self.db.flush()

    def open_stream(self, key):
        if not key.startswith(PREFIX):
            if self.fallback is None:
                raise RuntimeError("Private storage unavailable")
            return self.fallback.open_stream(key)
        obj = self._object(key)
        if obj is None:
            raise FileNotFoundError(key)
        return iter((obj.content,))

    def exists(self, key):
        if key.startswith(PREFIX):
            return self._object(key) is not None
        return self.fallback is not None and self.fallback.exists(key)

    def delete(self, key):
        if key.startswith(PREFIX):
            obj = self._object(key)
            if obj is not None:
                self.db.delete(obj)
                self.db.flush()
        elif self.fallback is not None:
            self.fallback.delete(key)
