"""数据库 schema 版本与巡检。

SQLite 的 create_all 只增表、不 ALTER 旧表，也没有版本记录。这里用
schema_meta 保存一个显式整数版本；每次破坏性/结构性变更必须递增，
init_db 时校验，旧代码打开新库会直接拒绝，而不是静默写坏数据。
"""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from mqt.db.models import SchemaMeta

SCHEMA_VERSION = 1
VERSION_KEY = "schema_version"
CORE_TABLES = frozenset(
    {
        "bars",
        "universe",
        "market_tasks",
        "mining_tasks",
        "factor_panel_cache",
        "index_constituents",
        "schema_meta",
        "backtest_runs",
        "paper_accounts",
    }
)


def ensure_schema_version(db: Session, *, version: int = SCHEMA_VERSION) -> int:
    """读取/写入版本；库版本高于代码版本时拒绝启动。"""
    row = db.get(SchemaMeta, VERSION_KEY)
    if row is None:
        db.add(SchemaMeta(key=VERSION_KEY, value=str(version)))
        db.commit()
        return version
    try:
        current = int(row.value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"schema_meta 版本非法: {row.value!r}") from exc
    if current > version:
        raise RuntimeError(
            f"数据库 schema v{current} 高于代码支持的 v{version}，请升级代码后再启动"
        )
    if current < version:
        row.value = str(version)
        db.commit()
        return version
    return current


def schema_info(db: Session) -> dict[str, object]:
    """版本、核心表完整性、SQLite 页面占用（只读巡检）。"""
    bind = db.get_bind()
    tables = set(inspect(bind).get_table_names())
    info: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "stored_version": None,
        "missing_core_tables": sorted(CORE_TABLES - tables),
        "tables": len(tables),
    }
    row = db.get(SchemaMeta, VERSION_KEY)
    if row is not None:
        info["stored_version"] = row.value
    if bind.dialect.name == "sqlite":
        page_count = db.execute(text("PRAGMA page_count")).scalar()
        page_size = db.execute(text("PRAGMA page_size")).scalar()
        freelist = db.execute(text("PRAGMA freelist_count")).scalar()
        if page_count and page_size:
            info["db_mb"] = round(int(page_count) * int(page_size) / 1024 / 1024, 1)
        info["freelist_pages"] = int(freelist or 0)
    return info
