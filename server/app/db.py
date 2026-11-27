from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

SessionLocal = sessionmaker(expire_on_commit=False)
engine: Engine | None = None


def init_engine(url: str | None = None) -> Engine:
    """สร้าง engine (เรียกตอนเริ่มแอป หรือใน test เพื่อใช้ฐานข้อมูลแยก)"""
    global engine
    url = url or settings.database_url
    is_sqlite = url.startswith("sqlite")
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 15} if is_sqlite else {},
        pool_pre_ping=True,
    )
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    SessionLocal.configure(bind=engine)
    return engine


def create_schema() -> None:
    from .models import Base

    assert engine is not None
    Base.metadata.create_all(engine)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
