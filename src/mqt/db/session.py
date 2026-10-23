from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from mqt.config import database_url as _database_url
from mqt.db.models import Base

_DATABASE_URL = _database_url()

_IS_SQLITE = _DATABASE_URL.startswith("sqlite")

# SQLite 文件库用 NullPool：每会话新建连接，避免 QueuePool(5+10) 在多进程
# 下载/并发研究下耗尽（曾实际触发 QueuePool limit ... connection timed out）。
engine = create_engine(
    _DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30} if _IS_SQLITE else {},
    poolclass=NullPool if _IS_SQLITE else None,
)

if _IS_SQLITE:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record) -> None:  # type: ignore[no-untyped-def]
        """逐连接 PRAGMA：WAL + 等锁而非立即报错 + NORMAL 同步（性能/安全折中）。"""
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=10000")  # 等锁最多 10s（原为立即失败）
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _ensure_schema() -> None:
    """存量 SQLite 补列（create_all 不会 ALTER 已有表）。"""
    with engine.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(universe)"))}
        if cols and "market" not in cols:
            conn.execute(text("ALTER TABLE universe ADD COLUMN market VARCHAR(8) DEFAULT 'A'"))
            conn.execute(text("UPDATE universe SET market='A' WHERE market IS NULL OR market=''"))
            conn.commit()
        if cols and "status" not in cols:
            conn.execute(text("ALTER TABLE universe ADD COLUMN status VARCHAR(16) DEFAULT 'active'"))
            conn.execute(text("UPDATE universe SET status='active' WHERE status IS NULL OR status=''"))
            conn.commit()


def init_db() -> None:
    Base.metadata.create_all(engine)
    _ensure_schema()
    from mqt.db.schema import ensure_schema_version

    with SessionLocal() as session:
        ensure_schema_version(session)


def get_session() -> Session:
    return SessionLocal()


def get_request_session() -> Iterator[Session]:
    """FastAPI 请求作用域：结束时关闭连接并回滚未提交事务。"""
    with get_session() as session:
        yield session
