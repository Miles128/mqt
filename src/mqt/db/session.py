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


def _ensure_schema() -> None:
    """存量 SQLite 补列（create_all 不会 ALTER 已有表）。"""
    with engine.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(universe)"))}
        if cols and "market" not in cols:
            conn.execute(text("ALTER TABLE universe ADD COLUMN market VARCHAR(8) DEFAULT 'A'"))
            conn.execute(text("UPDATE universe SET market='A' WHERE market IS NULL OR market=''"))
            conn.commit()


def init_db() -> None:
    Base.metadata.create_all(engine)
    _ensure_schema()


def get_session() -> Session:
    return SessionLocal()
