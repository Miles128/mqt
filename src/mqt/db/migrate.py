"""数据库迁移（Alembic）：替代手写补列。

调用方只需 `init_db()`。存量库首次升级时自动 stamp 到 head：
老库由 create_all 建立，没有 alembic_version，先补历史增量列再标记基线。
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.pool import NullPool

from mqt.config import database_url
from mqt.db.models import Base

logger = logging.getLogger(__name__)

_MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def _config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.set_main_option("path_separator", "os")
    cfg.attributes["database_url"] = url
    return cfg


def _legacy_upgrade_columns(engine: Engine, tables: set[str]) -> None:
    """create_all 时代的历史增量列（仅 SQLite，且表已存在）。"""
    if engine.dialect.name != "sqlite" or "universe" not in tables:
        return
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(universe)"))}
        if "market" not in cols:
            conn.execute(text("ALTER TABLE universe ADD COLUMN market VARCHAR(8) DEFAULT 'A'"))
            conn.execute(text("UPDATE universe SET market='A' WHERE market IS NULL OR market=''"))
        if "status" not in cols:
            conn.execute(text("ALTER TABLE universe ADD COLUMN status VARCHAR(16) DEFAULT 'active'"))
            conn.execute(text("UPDATE universe SET status='active' WHERE status IS NULL OR status=''"))


def _stamp_legacy(engine: Engine) -> bool:
    """无 alembic_version 但有业务表 → 视为 create_all 旧库，标记为当前 head。"""
    tables = set(inspect(engine).get_table_names())
    if "alembic_version" in tables or not (tables & set(Base.metadata.tables)):
        return False
    _legacy_upgrade_columns(engine, tables)
    command.stamp(_config(str(engine.url)), "head")
    logger.info("旧库已标记为 Alembic head（%d 张表）", len(tables))
    return True


def upgrade_to_head(url: str | None = None) -> None:
    """升级到最新 schema；新库直接建表，旧库先 stamp 再升级。"""
    target = url or database_url()
    engine = create_engine(
        target,
        poolclass=NullPool if target.startswith("sqlite") else None,
    )
    try:
        _stamp_legacy(engine)
        command.upgrade(_config(target), "head")
        # 兜底：若旧库备份缺少基线中的部分后期表（如 valuation_bars），幂等补齐。
        Base.metadata.create_all(engine)
    finally:
        engine.dispose()
