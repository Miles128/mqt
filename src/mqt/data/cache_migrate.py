"""一次性迁移：把主库里的旧 factor_panel_cache 表搬到独立缓存库。

背景：缓存拆分为独立文件 mqt-cache.db（见 mqt.db.cache）。旧部署的主库
仍有 factor_panel_cache 表（v9 面板约 1GB/指纹）。本模块把尚存指纹原样
复制进缓存库（INSERT OR REPLACE，幂等），核对后删除主库旧表并 VACUUM，
把主库从「行情 + 16.6GB 缓存」缩回纯行情体积。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

_COLUMNS = (
    "params_fp, symbol, start, horizon, factor_keys_json, dates_json, "
    "values_blob, forward_blob, max_bar_date, computed_at"
)
_INSERT = (
    "INSERT OR REPLACE INTO factor_panel_cache "
    f"({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def migrate_legacy_panel_cache(
    main_db_path: str, *, batch: int = 100, vacuum: bool = False
) -> dict[str, Any]:
    """复制旧缓存表 → 缓存库，删主库旧表（可选 VACUUM）。无旧表时幂等返回。"""
    from mqt.db.cache import engine as cache_engine, ensure_cache_schema

    main_file = Path(main_db_path).resolve()
    if not main_file.exists():
        raise FileNotFoundError(f"主库不存在: {main_file}")

    # 确认旧表存在（只读打开，不锁写）
    probe = sqlite3.connect(f"file:{main_file}?mode=ro", uri=True)
    try:
        has = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='factor_panel_cache'"
        ).fetchone()
        total = int(probe.execute("SELECT COUNT(*) FROM factor_panel_cache").fetchone()[0]) if has else 0
    finally:
        probe.close()
    if not has:
        return {"status": "no_legacy_table", "legacy_rows": 0, "copied": 0}

    cache_url = str(cache_engine.url)
    if not cache_url.startswith("sqlite:///"):
        raise RuntimeError(f"缓存库必须是 SQLite 文件: {cache_url}")
    cache_file = Path(cache_url.removeprefix("sqlite:///")).resolve()
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    ensure_cache_schema()

    src = sqlite3.connect(f"file:{main_file}?mode=ro", uri=True)
    dst = sqlite3.connect(str(cache_file), timeout=30)
    copied = 0
    try:
        cur = src.execute(f"SELECT {_COLUMNS} FROM factor_panel_cache")
        while True:
            rows = cur.fetchmany(batch)
            if not rows:
                break
            dst.executemany(_INSERT, rows)
            dst.commit()
            copied += len(rows)
        dst_count = int(dst.execute("SELECT COUNT(*) FROM factor_panel_cache").fetchone()[0])
    finally:
        dst.close()
        src.close()
    if copied != total:
        raise RuntimeError(f"迁移行数不一致：旧表 {total}，复制 {copied}")

    rw = sqlite3.connect(str(main_file), timeout=30)
    try:
        rw.execute("DROP TABLE factor_panel_cache")
        rw.commit()
        if vacuum:
            rw.execute("VACUUM")
    finally:
        rw.close()
    return {
        "status": "ok",
        "legacy_rows": total,
        "copied": copied,
        "cache_rows": dst_count,
        "dropped": True,
        "vacuumed": bool(vacuum),
        "cache_file": str(cache_file),
    }
