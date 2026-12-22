"""研究面板缓存库：独立 SQLite 文件（默认 mqt-cache.db），与行情主库分离。

为什么：factor_panel_cache 曾占主库 16.6GB / 18GB，备份、VACUUM、拷贝都按
18GB 计费；而它是按指纹整组淘汰、可重建的派生数据。拆出后主库只留行情
（~1.5GB），缓存文件可单独删除、单独重建。

约定：对外的业务函数仍接收 Session 参数（缓存相关函数传缓存会话），
这里只负责引擎/会话工厂与建表。
"""

from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from mqt.config import cache_database_url as _cache_url

_CACHE_DATABASE_URL = _cache_url()

_IS_SQLITE = _CACHE_DATABASE_URL.startswith("sqlite")

# 与主库同策略：NullPool（每会话新建连接，避免多进程/并发耗尽连接池）。
engine: Engine = create_engine(
    _CACHE_DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30} if _IS_SQLITE else {},
    poolclass=NullPool if _IS_SQLITE else None,
)

if _IS_SQLITE:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record) -> None:  # type: ignore[no-untyped-def]
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=10000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


CacheSessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

_schema_ready = False


def ensure_cache_schema() -> None:
    """首次使用建表（幂等）。缓存库允许整体删除后自动重建。"""
    global _schema_ready
    if _schema_ready:
        return
    from mqt.db.models import CacheBase

    CacheBase.metadata.create_all(engine)
    _schema_ready = True


def get_cache_session() -> Session:
    ensure_cache_schema()
    return CacheSessionLocal()
