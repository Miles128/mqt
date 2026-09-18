"""数据访问层：批量行情读取的唯一入口。

动机（审计 A7）：此前 duckdb/parquet/sqlite3 三条读取路径散落在研究层
（panel_builder），且**两条回退路径 dtype 不一致**（duckdb 的 date 是
datetime、change_pct 是 float64；sqlite3 的 date 是 str、change_pct 是
object）——一旦 duckdb 失败静默回退，研究结果的 dtype 语义就变了。

本模块：
1. 收敛读取路径与选择逻辑（Parquet 快照 → DuckDB → 原生 sqlite3）；
2. 统一归一化返回值 dtype，使两条路径**逐值且逐 dtype 等价**（有测试锁定）；
3. 让研究层只依赖"给我一个 DataFrame"，不关心底层 IO。
"""

from __future__ import annotations

import logging
import threading

import pandas as pd

from mqt.db.sqlsafe import idents, read_source

logger = logging.getLogger(__name__)

BAR_COLUMNS = [
    "symbol", "date", "open", "high", "low", "close", "volume", "amount", "change_pct",
]

_DUCK_LOCAL = threading.local()
_SQLITE_BATCH = 500


def duckdb_connection():
    """duckdb 连接 thread-local 单例（INSTALL sqlite 扩展 ~2-3s，每线程一次）。

    thread-local：API 线程池/后台任务线程各持独立连接，避免单连接跨线程
    死锁（duckdb 连接非线程安全）。
    """
    con = getattr(_DUCK_LOCAL, "conn", None)
    if con is None:
        import duckdb

        con = duckdb.connect()
        con.execute("INSTALL sqlite; LOAD sqlite;")
        _DUCK_LOCAL.conn = con
    return con


def normalize_bars(df: pd.DataFrame) -> pd.DataFrame:
    """统一 bars DataFrame 的 dtype（date→datetime64，数值→float64）。

    两条读取路径的原始 dtype 不同（见模块 docstring），归一化后等价。
    """
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    for col in ("open", "high", "low", "close", "volume", "amount", "change_pct"):
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    return out


def read_bars_bulk(
    db_path: str, symbols: list[str], start: str | None, *, limit: int = 3000
) -> pd.DataFrame | None:
    """截面读取 bars（唯一入口）：优先 Parquet/DuckDB，失败回退 sqlite3。

    start：起始日；内部向前多取 365 天作为因子预热窗口（与历史行为一致）。
    返回归一化后的 DataFrame；无数据返回 None。
    """
    try:
        frame = _read_via_duckdb(db_path, symbols, start)
    except (ImportError, ModuleNotFoundError):
        raise  # 自身模块缺失属致命错误，不得静默降级
    except Exception as exc:  # noqa: BLE001
        logger.warning("duckdb 读取失败，回退 sqlite3: %s", exc)
        frame = _read_via_sqlite3(db_path, symbols, start, limit=limit)
    if frame is None or frame.empty:
        return None
    return normalize_bars(frame)


def _read_via_duckdb(db_path: str, symbols: list[str], start: str | None) -> pd.DataFrame:
    con = duckdb_connection()
    # 仓库最新日线（universe 表很小，聚合快）→ 判断 Parquet 快照是否同步
    try:
        current_max = con.execute(
            "SELECT MAX(last_bar_date) FROM sqlite_scan(?, 'universe')", [db_path]
        ).fetchone()[0]
    except Exception:  # noqa: BLE001
        current_max = None
    from mqt.data.parquet_store import bars_source_sql

    source = read_source(bars_source_sql(db_path, current_max=current_max))
    from_sqlite = "sqlite_scan" in source

    cols = idents(BAR_COLUMNS)
    where: list[str] = []
    params: list[object] = []
    if from_sqlite:
        # 注意：bars_source_sql 已将 db_path 内联为字面量（非 ? 占位），
        # 因此这里不能额外 append db_path —— 否则参数计数不匹配（曾是有
        # Parquet 时不触发、缺失时才崩的隐藏 bug）
        where.append("adjust='qfq'")
    if symbols:
        where.append("symbol IN ({})".format(",".join("?" * len(symbols))))
        params.extend(symbols)
    if start is not None:
        cutoff = (pd.Timestamp(start) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
        where.append("date >= ?")
        params.append(cutoff)
    sql = f"SELECT {cols} FROM {source}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY symbol, date"
    return con.execute(sql, params).df()


def _read_via_sqlite3(
    db_path: str, symbols: list[str], start: str | None, *, limit: int = 3000
) -> pd.DataFrame | None:
    import sqlite3

    conn = sqlite3.connect(db_path)
    try:
        rows = []
        for i in range(0, len(symbols), _SQLITE_BATCH):
            batch = symbols[i : i + _SQLITE_BATCH]
            placeholders = ",".join("?" * len(batch))
            params: list[object] = [*batch]
            where = f"adjust='qfq' AND symbol IN ({placeholders})"
            if start is not None:
                cutoff = (pd.Timestamp(start) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
                where += " AND date >= ?"
                params.append(cutoff)
            sql = (
                f"SELECT {', '.join(BAR_COLUMNS)} "
                "FROM (SELECT b.*, ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn "
                f"FROM bars b WHERE {where}) WHERE rn <= {int(limit)} ORDER BY symbol, date"
            )
            rows.extend(conn.execute(sql, params).fetchall())
        if not rows:
            return None
        return pd.DataFrame(rows, columns=BAR_COLUMNS)
    finally:
        conn.close()
