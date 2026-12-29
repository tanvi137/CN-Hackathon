from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.studio_text_storage import StudioTextStorage, TEXT_LIMIT, validate_text


def test_text_validation(tmp_path):
    path = tmp_path / "document"
    for data, valid in [
        ("Hello café\n".encode(), True),
        (b"hello\x00world", False),
        (b"\xff", False),
        (b"   ", False),
        (b"a" * (TEXT_LIMIT + 1), False),
    ]:
        path.write_bytes(data)
        assert validate_text(path) is valid


def test_private_text_storage(tmp_path):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    path = tmp_path / "document"
    path.write_bytes(b"Private text")
    with Session(engine) as db:
        storage = StudioTextStorage(db)
        storage.put_file("dbtext/studio/example", path)
        db.commit()
        assert b"".join(storage.open_stream("dbtext/studio/example")) == b"Private text"
        assert not storage.exists("other")
        storage.delete("dbtext/studio/example")
        db.commit()
        assert not storage.exists("dbtext/studio/example")
