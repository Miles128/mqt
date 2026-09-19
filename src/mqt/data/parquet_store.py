"""Parquet 分析层：把大表（bars/valuation_bars）导出为 Parquet，研究读取走
DuckDB 列式扫描。

为什么（审计 #4）：SQLite 单文件在 4GB 量级时，研究读取与下载写入争抢锁；
Parquet 列式 + DuckDB 并行扫描让 1400 万行 bars 的截面读取从分钟级降到秒级，
且读取不再需要在写库上加锁。SQLite 保留为事务/元数据库。

用法：
    mqt export-parquet            # 导出（默认 2014 起，ZSTD 压缩）
    panel_builder 读 bars 时自动优先 Parquet（不存在则回退 sqlite_scan）
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from mqt.db.sqlsafe import literal

logger = logging.getLogger(__name__)

# bars 研究读取所需列（与 panel_builder._BAR_COLUMNS 对齐）
_BARS_COLS = "symbol, date, open, high, low, close, volume, amount, change_pct"
_VALUATION_COLS = (
    "symbol, date, pe, pe_ttm, pb, ps, ps_ttm, dv_ratio, dv_ttm, total_mv, circ_mv"
)


def parquet_dir() -> Path:
    """Parquet 目录（配置见 mqt.config.parquet_dir）。"""
    from mqt.config import parquet_dir as _pd

    return _pd()


def bars_parquet() -> Path:
    return parquet_dir() / "bars.parquet"


def valuation_parquet() -> Path:
    return parquet_dir() / "valuation_bars.parquet"


def _duckdb_con():  # type: ignore[no-untyped-def]
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL sqlite; LOAD sqlite;")
    return con


def export_bars(db_path: str, *, start: str, out: Path | None = None) -> dict[str, Any]:
    """bars 表 → Parquet（仅 qfq，start 起）。返回行数与体积。"""
    out = out or bars_parquet()
    iso = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
    con = _duckdb_con()
    con.execute(
        f"COPY (SELECT {_BARS_COLS} FROM sqlite_scan(?, 'bars') "
        "WHERE adjust='qfq' AND date >= ?) "
        f"TO '{out}' (FORMAT PARQUET, COMPRESSION ZSTD)",
        [db_path, iso],
    )
    n = con.execute(f"SELECT COUNT(*) FROM read_parquet({literal(str(out))})").fetchone()[0]
    con.close()
    logger.info("导出 bars.parquet: %d 行 → %s", n, out)
    return {"table": "bars", "rows": int(n), "path": str(out), "mb": round(out.stat().st_size / 1e6, 1)}


def export_valuation(
    db_path: str, *, start: str, out: Path | None = None
) -> dict[str, Any]:
    """valuation_bars 表 → Parquet（start 起）。"""
    out = out or valuation_parquet()
    iso = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
    con = _duckdb_con()
    con.execute(
        f"COPY (SELECT {_VALUATION_COLS} FROM sqlite_scan(?, 'valuation_bars') "
        "WHERE date >= ?) "
        f"TO '{out}' (FORMAT PARQUET, COMPRESSION ZSTD)",
        [db_path, iso],
    )
    n = con.execute(f"SELECT COUNT(*) FROM read_parquet({literal(str(out))})").fetchone()[0]
    con.close()
    logger.info("导出 valuation_bars.parquet: %d 行 → %s", n, out)
    return {
        "table": "valuation_bars", "rows": int(n), "path": str(out),
        "mb": round(out.stat().st_size / 1e6, 1),
    }


def export_all(db_path: str, *, start: str) -> dict[str, Any]:
    """导出 bars + valuation_bars，并写新鲜度 meta（max_date）。"""
    revision = bars_revision(db_path)
    result = {
        "start": start,
        "tables": [
            export_bars(db_path, start=start),
            export_valuation(db_path, start=start),
        ],
    }
    # 记录每表最新日期：读取路径据此判断 Parquet 是否与仓库同步
    import json

    con = _duckdb_con()
    meta = {
        "bars": con.execute(f"SELECT MAX(date) FROM read_parquet({literal(str(bars_parquet()))})").fetchone()[0],
        "valuation_bars": con.execute(
            f"SELECT MAX(date) FROM read_parquet({literal(str(valuation_parquet()))})"
        ).fetchone()[0],
    }
    con.close()
    # 导出前捕获修订号：导出期间若有写入，读路径会拒绝该快照。
    meta["bars_revision"] = revision
    meta["database"] = str(Path(db_path).resolve())
    (parquet_dir() / "_meta.json").write_text(
        json.dumps({k: (str(v) if v is not None else None) for k, v in meta.items()})
    )
    result["meta"] = meta
    return result


def parquet_max_date(table: str) -> str | None:
    """Parquet meta 中记录的某表最新日期（无则 None）。"""
    import json

    meta_file = parquet_dir() / "_meta.json"
    if not meta_file.exists():
        return None
    try:
        return json.loads(meta_file.read_text()).get(table)
    except Exception:  # noqa: BLE001
        return None


def bars_source_sql(db_path: str, *, current_max: str | None) -> str:
    """bars 读取源：Parquet 与仓库同步则用之，否则回退 SQLite 列式扫描。

    current_max：仓库当前最新日线（universe.max(last_bar_date)）；不一致说明
    Parquet 快照落后于下载，回退 SQLite 保证正确性。
    """
    pq = bars_parquet()
    if pq.exists() and parquet_max_date("database") == str(Path(db_path).resolve()) and parquet_max_date("bars_revision") == bars_revision(db_path):
        meta_max = parquet_max_date("bars")
        if current_max is None or (meta_max is not None and str(meta_max) >= str(current_max)):
            return f"read_parquet({literal(str(pq))})"
    return f"sqlite_scan({literal(db_path)}, 'bars')"


def bars_revision(db_path: str) -> str:
    """只读旧库也可用；缺少修订表表示升级前的数据版本。"""
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        try:
            row = conn.execute("SELECT token FROM warehouse_revisions WHERE name='bars'").fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return "legacy"
        return row[0] if row else "legacy"
