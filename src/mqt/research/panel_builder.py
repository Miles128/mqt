"""截面面板构建：全市场逐股月末截面（因子值 + 未来收益）。

计算（无缓存）：单股评估 / forkserver 并行分片 / 宽表组装。
缓存见 panel_cache.py，IC/ML 统计见 ic_report.py。
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import threading
from dataclasses import dataclass

import numpy as np
import pandas as pd

from mqt.config import DATA_START
from mqt.data.parquet_store import bars_source_sql
from mqt.db.sqlsafe import idents, read_source
from mqt.expressions.engine import FactorDef, eval_factor
from mqt.research.tradable import is_tradable_bar, trading_day_forward

logger = logging.getLogger(__name__)

def panel_workers() -> int:
    """面板构建并发度（配置见 mqt.config.panel_workers）。"""
    from mqt.config import panel_workers as _pw

    return _pw()


_WORKERS = panel_workers()

_BAR_COLUMNS = [
    "symbol", "date", "open", "high", "low", "close", "volume", "amount", "change_pct",
]

def _section_dates(index: pd.DatetimeIndex, freq: str) -> pd.DatetimeIndex:
    """交易日索引 → 完整截面日。

    freq=M：自然月末附近最后交易日（距月末 ≤5 天，与历史月末面板一致）。
    freq=W：W-FRI 当周最后交易日；周三及更早收官视为当周未走完，丢弃。
    """
    if index.empty:
        return index
    dummy = pd.Series(True, index=index)
    if freq == "W":
        last = dummy.groupby(index.to_period("W-FRI")).tail(1)
        last = last[last.index.weekday >= 3]
        return last.index
    if freq == "M":
        last = dummy.groupby(index.to_period("M")).tail(1)
        month_end = last.index.to_period("M").to_timestamp(how="end")
        last = last[last.index >= month_end - pd.Timedelta(days=5)]
        return last.index
    raise ValueError(f"未知截面频率: {freq}")


@dataclass(frozen=True)
class PanelRow:
    """单只股票的截面序列：月末日期 → 因子值 + 未来收益。"""

    symbol: str
    dates: list[str]
    factor_values: dict[str, list[float | None]]
    forward_returns: list[float | None]


# 进程池全局：因子列表（fork 前由主进程设置，worker 继承）+ 每 worker 分片 cache
FACTOR_PANEL_LIST: list[FactorDef] = []
_BARS_CACHE: dict[str, pd.DataFrame] = {}


def _load_stock_panel(args: tuple[str, str, int] | tuple[str, str, int, str]) -> PanelRow | None:
    """worker：单只股票 → 月末/周末截面值（所有因子一次算完）。

    数据源：优先 _BARS_CACHE（worker 初始化分片预读）；
    否则各自连 DB（串行/线程回退路径）。
    """
    symbol, start, horizon = args[0], args[1], args[2]
    freq = args[3] if len(args) > 3 else "M"
    df = _BARS_CACHE.get(symbol)
    if df is None:
        from mqt.db.session import SessionLocal

        session = SessionLocal()
        try:
            from mqt.data.warehouse import get_bars

            bars = get_bars(session, symbol, limit=3000)
            if len(bars) < 120:
                return None
            df = _bars_to_frame(bars)
        except Exception as exc:  # noqa: BLE001
            logger.debug("股票 %s 面板构建失败: %s", symbol, exc)
            return None
        finally:
            session.close()
    return _compute_panel(symbol, df, horizon, start, freq=freq)


def _bars_to_frame(bars: list[dict[str, object]]) -> pd.DataFrame:
    df = pd.DataFrame(bars)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    return df


def _compute_panel(
    symbol: str,
    df: pd.DataFrame,
    horizon: int,
    start: str | None = None,
    freq: str = "M",
) -> PanelRow | None:
    """纯计算（无 I/O）：月末或周末截面 → 因子值 + 未来收益。"""
    if len(df) < 120:
        return None
    close = df["close"].astype(float)

    section = df.loc[_section_dates(df.index, freq)]
    if len(section) < 6:
        return None
    if start is not None:
        section = section[section.index >= pd.Timestamp(start)]
        if len(section) < 6:
            return None
    section_ts = [
        ts
        for ts in section.index
        if is_tradable_bar(
            symbol,
            volume=section.loc[ts, "volume"] if "volume" in section.columns else None,
            change_pct=section.loc[ts, "change_pct"] if "change_pct" in section.columns else None,
        )
    ]
    if len(section_ts) < 6:
        return None

    forward: list[float | None] = []
    for ts in section_ts:
        forward.append(trading_day_forward(close, ts, horizon))

    factor_values: dict[str, list[float | None]] = {}
    from mqt.expressions.evaluator import _base_namespace

    ns = _base_namespace(df)  # 共享基础命名空间：251 因子不再重复复制列
    for factor in FACTOR_PANEL_LIST:
        try:
            series = eval_factor(df, factor, FACTOR_PANEL_LIST, ns=ns)
            values = series.loc[section_ts]
            factor_values[factor.key] = [
                float(v) if v == v else None for v in values.tolist()
            ]
        except ValueError:
            factor_values[factor.key] = [None] * len(section_ts)
    return PanelRow(
        symbol=symbol,
        dates=[ts.strftime("%Y-%m-%d") for ts in section_ts],
        factor_values=factor_values,
        forward_returns=forward,
    )
def _preload_bars(
    symbols: list[str],
    chunk: int = 500,
    limit: int = 3000,
    start: str | None = None,
    fundamental_cols: tuple[str, ...] = (),
) -> dict[str, pd.DataFrame]:
    """主进程批量预读 bars（duckdb 列式直读 sqlite 文件），供 fork worker 共享。

    duckdb sqlite_scan 列式扫描比 SQLAlchemy ORM 逐行反序列化快 ~4x
    （338 万根 43s → ~11s）；窗口截断（limit）移到 pandas 侧做——
    duckdb 对 sqlite_scan 的 ROW_NUMBER 无优化（170s）。
    start：截面起点；预读截断到 start 前 1 年（覆盖最大 250 交易日窗口）。
    fundamental_cols：批量合并基本面列（估值日频 merge+ffill /
    财务季频按公告日 merge_asof），让截面因子可引用市值/估值/财务指标。
    """
    from mqt.db.session import SessionLocal

    session = SessionLocal()
    db_path = session.get_bind().url.database
    session.close()

    frame = _read_bars_duckdb(db_path, symbols, start)
    cache: dict[str, pd.DataFrame] = {}
    if frame is None or frame.empty:
        return cache
    frame["date"] = pd.to_datetime(frame["date"])
    # SQL 已按 (symbol, date) 排序：numpy 边界切分代替 groupby
    # （338 万行 groupby 是 preload 最大耗时点）
    sym_arr = frame["symbol"].to_numpy()
    boundaries = np.flatnonzero(sym_arr[1:] != sym_arr[:-1]) + 1
    starts = np.concatenate([[0], boundaries])
    ends = np.concatenate([boundaries, [len(frame)]])
    for start_i, end_i in zip(starts, ends, strict=False):
        sub = frame.iloc[start_i:end_i]
        if len(sub) > limit:
            sub = sub.iloc[-limit:]
        cache[sub["symbol"].iloc[0]] = sub.set_index("date")
    if fundamental_cols:
        cache = _merge_fundamental_batch(cache, fundamental_cols)
    return cache


_DUCK_LOCAL = threading.local()


def _duckdb_connection():
    """duckdb 连接 thread-local 单例（INSTALL sqlite 扩展 ~2-3s，每线程只做一次）。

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


def _read_bars_duckdb(
    db_path: str, symbols: list[str], start: str | None
) -> pd.DataFrame | None:
    """duckdb 列式读 bars（优先 Parquet 快照，失败/落后回退 sqlite_scan）。"""
    try:
        # 模块级导入（自身模块缺失应显式失败，而不是被 except 吞掉降级——
        # 曾因此掩盖 parquet_store.py 未入库的故障）
        con = _duckdb_connection()
        # 仓库最新日线（universe 表很小，聚合快）→ 判断 Parquet 是否同步
        try:
            current_max = con.execute(
                "SELECT MAX(last_bar_date) FROM sqlite_scan(?, 'universe')", [db_path]
            ).fetchone()[0]
        except Exception:  # noqa: BLE001
            current_max = None
        source = read_source(bars_source_sql(db_path, current_max=current_max))
        from_sqlite = "sqlite_scan" in source

        cols = idents(
            ["symbol", "date", "open", "high", "low", "close", "volume", "amount", "change_pct"]
        )
        where: list[str] = []
        params: list[object] = []
        if from_sqlite:
            params.append(db_path)  # sqlite_scan 的 ? 占位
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
    except (ImportError, ModuleNotFoundError):
        raise  # 自身模块缺失属致命错误，不得静默降级
    except Exception as exc:  # noqa: BLE001
        logger.warning("duckdb 读取失败，回退 sqlite3: %s", exc)
        return _read_bars_sqlite3(db_path, symbols, start)


def _read_bars_sqlite3(
    db_path: str, symbols: list[str], start: str | None, limit: int = 3000
) -> pd.DataFrame | None:
    import sqlite3

    conn = sqlite3.connect(db_path)
    try:
        rows = []
        for i in range(0, len(symbols), 500):
            batch = symbols[i : i + 500]
            placeholders = ",".join("?" * len(batch))
            params: list[object] = [*batch]
            where = f"adjust='qfq' AND symbol IN ({placeholders})"
            if start is not None:
                cutoff = (pd.Timestamp(start) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
                where += " AND date >= ?"
                params.append(cutoff)
            sql = (
                "SELECT symbol, date, open, high, low, close, volume, amount, change_pct "
                "FROM (SELECT b.*, ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn "
                f"FROM bars b WHERE {where}) WHERE rn <= {limit} ORDER BY symbol, date"
            )
            rows.extend(conn.execute(sql, params).fetchall())
        if not rows:
            return None
        return pd.DataFrame(rows, columns=_BAR_COLUMNS)
    finally:
        conn.close()


def _merge_fundamental_batch(
    cache: dict[str, pd.DataFrame], cols: tuple[str, ...]
) -> dict[str, pd.DataFrame]:
    """批量合并基本面列到每只股票的 bars DataFrame。

    - 估值（日频）：按 (symbol, date) 左连接 + ffill（缺失列不 merge）；
    - 财务（季频）：按公告日 merge_asof(backward)，公告日后生效（防前视）。
    """
    from sqlalchemy import select

    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS
    from mqt.db.models import Financial, ValuationBar
    from mqt.db.session import SessionLocal

    val_cols = [c for c in VALUATION_COLUMNS if c in cols]
    fin_cols = [c for c in FINANCIAL_COLUMNS if c in cols]
    if not val_cols and not fin_cols:
        return cache
    symbols = list(cache)

    session = SessionLocal()
    try:
        if val_cols:
            rows = session.execute(
                select(ValuationBar.symbol, ValuationBar.date, *[getattr(ValuationBar, c) for c in val_cols])
                .where(ValuationBar.symbol.in_(symbols))
                .order_by(ValuationBar.symbol, ValuationBar.date)
            ).all()
            if rows:
                val_df = pd.DataFrame(
                    rows, columns=["symbol", "date", *val_cols]
                )
                val_df["date"] = pd.to_datetime(val_df["date"]).astype("datetime64[us]")
                for sym, sub in val_df.groupby("symbol"):
                    frame = cache.get(sym)
                    if frame is None:
                        continue
                    sub = sub.set_index("date")
                    for col in val_cols:
                        series = sub[col].dropna()
                        if series.empty:
                            continue
                        merged = frame.merge(
                            series.rename("val"), left_index=True, right_index=True, how="left"
                        )
                        frame[col] = merged["val"].ffill()

        if fin_cols:
            rows = session.scalars(
                select(Financial)
                .where(Financial.symbol.in_(symbols))
                .order_by(Financial.symbol, Financial.announce_date)
            ).all()
            if rows:
                for sym, sub in _group_financial_rows(rows, fin_cols).items():
                    frame = cache.get(sym)
                    if frame is None:
                        continue
                    fin_df = pd.DataFrame(sub)
                    fin_df["announce_date"] = pd.to_datetime(fin_df["announce_date"]).astype(
                        "datetime64[us]"
                    )
                    fin_df = fin_df.sort_values("announce_date")
                    merged = pd.merge_asof(
                        frame.sort_index(),
                        fin_df,
                        left_index=True,
                        right_on="announce_date",
                        direction="backward",
                    )
                    merged.index = frame.index
                    for col in fin_cols:
                        if col in merged.columns:
                            cache[sym][col] = merged[col]
    finally:
        session.close()

    return cache


def _group_financial_rows(
    rows, cols: list[str]
) -> dict[str, list[dict[str, object]]]:
    """Financial 行按 symbol 分组，提取 metrics 中需要的列（公告日对齐）。"""
    grouped: dict[str, list[dict[str, object]]] = {}
    for r in rows:
        if r.announce_date is None:
            continue
        entry: dict[str, object] = {"announce_date": pd.Timestamp(r.announce_date)}
        for key in cols:
            value = (r.metrics or {}).get(key)
            if value is not None:
                entry[key] = value
        grouped.setdefault(r.symbol, []).append(entry)
    return grouped


def _compute_slice(
    args: tuple[list[str], list[FactorDef], str, int, tuple[str, ...], str]
) -> list[PanelRow]:
    """worker 任务 = 一个分片：预读该分片 + 全部因子计算。

    forkserver worker 是干净进程：FACTOR_PANEL_LIST 须随任务传入；
    _BARS_CACHE 仅本 worker 使用（任务数 == worker 数）。
    """
    slice_symbols, factors, start, horizon, fundamental_cols, freq = args
    global _BARS_CACHE, FACTOR_PANEL_LIST
    FACTOR_PANEL_LIST = factors
    if not _BARS_CACHE:
        from mqt.db.session import engine

        engine.dispose()  # 断开继承的连接，worker 用全新连接
        _BARS_CACHE = _preload_bars(slice_symbols, start=start, fundamental_cols=fundamental_cols)
    out: list[PanelRow] = []
    for symbol in slice_symbols:
        df = _BARS_CACHE.get(symbol)
        if df is None:
            continue
        result = _compute_panel(symbol, df, horizon, start, freq=freq)
        if result is not None:
            out.append(result)
    return out


def _compute_rows(
    symbols: list[str],
    factors: list[FactorDef],
    *,
    start: str,
    horizon: int,
    workers: int,
    fundamental_cols: tuple[str, ...] = (),
    freq: str = "M",
) -> list[PanelRow]:
    """核心计算：全因子逐只评估 → PanelRow 列表（无缓存，无组装）。"""
    global FACTOR_PANEL_LIST, _BARS_CACHE
    FACTOR_PANEL_LIST = list(factors)
    rows: list[PanelRow] = []
    if workers <= 1 or len(symbols) < 50:
        _BARS_CACHE.update(
            _preload_bars(symbols, start=start, fundamental_cols=fundamental_cols)
        )
        for symbol in symbols:
            result = _load_stock_panel((symbol, start, horizon, freq))
            if result is not None:
                rows.append(result)
        _BARS_CACHE = {}
    else:
        n_workers = min(workers, len(symbols))
        slices = [symbols[i::n_workers] for i in range(n_workers)]
        ctx = mp.get_context("forkserver")
        tasks = [
            (slice, list(factors), start, horizon, fundamental_cols, freq)
            for slice in slices
        ]
        with ctx.Pool(n_workers) as pool:
            for result in pool.map(_compute_slice, tasks):
                rows.extend(result)
        _BARS_CACHE = {}
    return rows


def _rows_to_frame(rows: list[PanelRow]) -> pd.DataFrame | None:
    """PanelRow 列表 → 宽表 (date, symbol, fwd_ret, <每因子一列>)。"""
    if not rows:
        return None
    frames: list[pd.DataFrame] = []
    for row in rows:
        frame = {
            "date": row.dates,
            "symbol": [row.symbol] * len(row.dates),
            "fwd_ret": row.forward_returns,
        }
        for key, values in row.factor_values.items():
            frame[key] = values
        frames.append(pd.DataFrame(frame))
    return pd.concat(frames, ignore_index=True)


def build_panel(
    symbols: list[str],
    factors: list[FactorDef],
    *,
    start: str = DATA_START,
    horizon: int = 20,
    max_stocks: int = 3000,
    workers: int = _WORKERS,
    fundamental_cols: tuple[str, ...] = (),
    freq: str = "M",
) -> pd.DataFrame | None:
    """并行构建截面面板：宽表 (date, symbol, fwd_ret, <每因子一列>)。

    策略：
    - 主进程一次批量读全部 bars（IN 查询，~14s/5539 只）；
    - fork 进程池纯计算（copy-on-write 共享 _BARS_CACHE，worker 零 DB 竞争）；
    - 默认串行（workers=1）兼容 & 稳；大样本推荐 workers=8~12。
    fundamental_cols：合并基本面列（如 total_mv/pe_ttm/eps），因子表达式可直接引用。
    宽表行数 = Σ 各股票月末 ≈ 5539×30，远小于长表（×因子数）。
    """
    if len(symbols) > max_stocks:
        from mqt.research.tradable import stride_sample

        symbols = stride_sample(symbols, max_stocks)
    rows = _compute_rows(
        symbols, factors, start=start, horizon=horizon, workers=workers,
        fundamental_cols=fundamental_cols, freq=freq,
    )
    return _rows_to_frame(rows)


# ── 因子面板持久化缓存 ─────────────────────────────────────────────
# 缓存粒度 = (参数指纹, symbol)：月末截面序列，float32 BLOB 存储。
# 命中 = 参数一致 + 数据仓库未推进（universe.last_bar_date ≤ 缓存时值）；
