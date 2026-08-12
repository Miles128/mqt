from __future__ import annotations

import os

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from mqt.db.models import Base

_DATABASE_URL = os.environ.get(
    "QUANTTRADE_DATABASE_URL",
    "sqlite:///./mqt.db",
)

engine = create_engine(_DATABASE_URL, connect_args={"check_same_thread": False})

# SQLite WAL：多进程并发写（全市场下载用 ProcessPool 各进程独立会话）
with engine.connect() as conn:
    conn.execute(text("PRAGMA journal_mode=WAL"))

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)


def get_session() -> Session:
    return SessionLocal()
