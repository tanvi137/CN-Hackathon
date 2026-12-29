from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings
from app.database_tls import database_connect_args

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=database_connect_args(settings.DATABASE_URL, settings.DB_TLS_VERIFY),
    pool_pre_ping=True,
    pool_recycle=3600,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db(request: Request):
    db = SessionLocal()
    request.state.db = db
    try:
        yield db
    except SQLAlchemyError:
        try:
            db.rollback()
        except Exception:
            # Keep the original database exception; close() still releases the session.
            pass
        raise
    finally:
        request.state.db = None
        db.close()
