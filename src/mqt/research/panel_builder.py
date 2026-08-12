"""截面面板构建：全市场逐股月末截面（因子值 + 未来收益）。

计算（无缓存）：单股评估 / forkserver 并行分片 / 宽表组装。
缓存见 panel_cache.py，IC/ML 统计见 ic_report.py。
"""

from __future__ import annotations

import logging
import multiprocessing as mp
from dataclasses import dataclass

import pandas as pd

from mqt.expressions.engine import FactorDef, eval_factor

logger = logging.getLogger(__name__)

_WORKERS = 1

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


def _load_stock_panel(args: tuple[str, str, int]) -> PanelRow | None:
    """worker：单只股票 → 月末截面值（所有因子一次算完）。

    数据源：优先 _BARS_CACHE（worker 初始化分片预读）；
    否则各自连 DB（串行/线程回退路径）。
    """
    symbol, start, horizon = args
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
    return _compute_panel(symbol, df, horizon, start)


def _bars_to_frame(bars: list[dict[str, object]]) -> pd.DataFrame:
    df = pd.DataFrame(bars)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    return df


def _compute_panel(
    symbol: str, df: pd.DataFrame, horizon: int, start: str | None = None
) -> PanelRow | None:
    """纯计算（无 I/O）：月未截面 → 因子值 + 未来收益。"""
    if len(df) < 120:
        return None
    close = df["close"].astype(float)

    month_end = df.groupby(df.index.to_period("M")).tail(1)
    if len(month_end) < 6:
        return None
    if start is not None:
        month_end = month_end[month_end.index >= pd.Timestamp(start)]
        if len(month_end) < 6:
            return None
    month_dates = list(month_end.index)

    forward: list[float | None] = []
    for ts in month_dates:
        idx = df.index.searchsorted(ts)
        future_idx = df.index.searchsorted(ts + pd.Timedelta(days=horizon * 2))
        if future_idx >= len(close):
            forward.append(None)
            continue
        cur = float(close.iloc[idx])
        fut = float(close.iloc[future_idx])
        if cur > 0:
            forward.append(fut / cur - 1)
        else:
            forward.append(None)

    factor_values: dict[str, list[float | None]] = {}
    for factor in FACTOR_PANEL_LIST:
        try:
            series = eval_factor(df, factor)
            month_values = series.loc[month_dates]
            factor_values[factor.key] = [
                float(v) if v == v else None for v in month_values.tolist()
            ]
        except ValueError:
            factor_values[factor.key] = [None] * len(month_dates)
    return PanelRow(
        symbol=symbol,
        dates=[ts.strftime("%Y-%m-%d") for ts in month_dates],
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
    """主进程批量预读 bars（IN 查询分块），供 fork worker 共享。

    limit=3000：与 get_bars 口径一致——因子窗口最大 250 日、月末截面只需
    最近 ~12 年数据，全量历史（5000~10000+ 根）白白放大滚动计算量。
    start：截面起点；预读截断到 start 前 1 年（覆盖最大 250 交易日窗口），
    避免 start 前的整段历史参与滚动计算。
    fundamental_cols：批量合并基本面列（估值日频 merge+ffill /
    财务季频按公告日 merge_asof），让截面因子可引用市值/估值/财务指标。
    """
    from sqlalchemy import func, select

    from mqt.db.models import Bar
    from mqt.db.session import SessionLocal

    cache: dict[str, pd.DataFrame] = {}
    session = SessionLocal()
    try:
        for i in range(0, len(symbols), chunk):
            batch = symbols[i : i + chunk]
            stmt = select(Bar).where(Bar.symbol.in_(batch), Bar.adjust == "qfq")
            if start is not None:
                cutoff = pd.Timestamp(start) - pd.Timedelta(days=365)
                stmt = stmt.where(Bar.date >= cutoff.date())
            rn = func.row_number().over(
                partition_by=Bar.symbol, order_by=Bar.date.desc()
            ).label("rn")
            ranked = stmt.with_only_columns(Bar.symbol, Bar.date, rn).subquery()
            rows = session.scalars(
                select(Bar).join(
                    ranked,
                    (ranked.c.symbol == Bar.symbol) & (ranked.c.date == Bar.date),
                ).where(ranked.c.rn <= limit).order_by(Bar.symbol, Bar.date)
            ).all()
            frame = pd.DataFrame([b.to_dict() for b in rows])
            if frame.empty:
                continue
            frame["date"] = pd.to_datetime(frame["date"])
            for sym, sub in frame.groupby("symbol"):
                cache[sym] = sub.set_index("date").sort_index()
        if fundamental_cols:
            cache = _merge_fundamental_batch(session, cache, fundamental_cols)
    finally:
        session.close()
    return cache


def _merge_fundamental_batch(
    session, cache: dict[str, pd.DataFrame], cols: tuple[str, ...]
) -> dict[str, pd.DataFrame]:
    """批量合并基本面列到每只股票的 bars DataFrame。

    - 估值（日频）：按 (symbol, date) 左连接 + ffill（缺失列不 merge）；
    - 财务（季频）：按公告日 merge_asof(backward)，公告日后生效（防前视）。
    """
    from sqlalchemy import select

    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS
    from mqt.db.models import Financial, ValuationBar

    val_cols = [c for c in VALUATION_COLUMNS if c in cols]
    fin_cols = [c for c in FINANCIAL_COLUMNS if c in cols]
    if not val_cols and not fin_cols:
        return cache
    symbols = list(cache)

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
    args: tuple[list[str], list[FactorDef], str, int, tuple[str, ...]]
) -> list[PanelRow]:
    """worker 任务 = 一个分片：预读该分片 + 全部因子计算。

    forkserver worker 是干净进程：FACTOR_PANEL_LIST 须随任务传入；
    _BARS_CACHE 仅本 worker 使用（任务数 == worker 数）。
    """
    slice_symbols, factors, start, horizon, fundamental_cols = args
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
        result = _compute_panel(symbol, df, horizon, start)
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
            result = _load_stock_panel((symbol, start, horizon))
            if result is not None:
                rows.append(result)
        _BARS_CACHE = {}
    else:
        n_workers = min(workers, len(symbols))
        slices = [symbols[i::n_workers] for i in range(n_workers)]
        ctx = mp.get_context("forkserver")
        tasks = [(slice, list(factors), start, horizon, fundamental_cols) for slice in slices]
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
    start: str = "20230101",
    horizon: int = 20,
    max_stocks: int = 3000,
    workers: int = _WORKERS,
    fundamental_cols: tuple[str, ...] = (),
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
        symbols = symbols[:max_stocks]
    rows = _compute_rows(
        symbols, factors, start=start, horizon=horizon, workers=workers,
        fundamental_cols=fundamental_cols,
    )
    return _rows_to_frame(rows)


# ── 因子面板持久化缓存 ─────────────────────────────────────────────
# 缓存粒度 = (参数指纹, symbol)：月末截面序列，float32 BLOB 存储。
# 命中 = 参数一致 + 数据仓库未推进（universe.last_bar_date ≤ 缓存时值）；
