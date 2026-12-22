"""截面面板构建：全市场逐股月末截面（因子值 + 未来收益）。

计算（无缓存）：单股评估 / forkserver 并行分片 / 宽表组装。
缓存见 panel_cache.py，IC/ML 统计见 ic_report.py。
"""

from __future__ import annotations

import logging
import multiprocessing as mp
from dataclasses import dataclass

import numpy as np
import pandas as pd

from mqt.config import DATA_START
from mqt.expressions.engine import FactorDef, eval_factor
from mqt.research.tradable import exec_day_flags, is_tradable_bar, trading_day_forward

logger = logging.getLogger(__name__)

def panel_workers() -> int:
    """面板构建并发度（配置见 mqt.config.panel_workers）。"""
    from mqt.config import panel_workers as _pw

    return _pw()


_WORKERS = panel_workers()

MIN_HISTORY_BARS = 120
"""截面日之前至少要有 120 根 bar（约半年）才纳入因子计算。

只判断 `len(df)`（整段历史）等于「等它上市满半年再回头补算」，新股上市
第 4 天就能进截面：2018 年 300747 以 4 根 bar 的因子值入池，吃满上市连板
（fwd_ret +133%）。2026-10 审计发现，Regime 2018-2023 的超额大半来自这类
新股与新板封板票，故在截面日期上做历史长度约束。
"""


def _section_dates(index: pd.DatetimeIndex, freq: str) -> pd.DatetimeIndex:
    """交易日索引 → 完整截面日。

    freq=D：每个交易日都是截面（样本最多，成本最高）。
    freq=W：W-FRI 当周最后交易日；周三及更早收官视为当周未走完，丢弃。
    freq=M：自然月末附近最后交易日（距月末 ≤5 天，与历史月末面板一致）。
    """
    if index.empty:
        return index
    dummy = pd.Series(True, index=index)
    if freq == "D":
        return index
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
    # 计算/缓存命中路径用 float64 ndarray（缺失 = NaN）；测试与外部构造仍可传 list。
    factor_values: dict[str, list[float | None] | np.ndarray]
    forward_returns: list[float | None] | np.ndarray
    label_ends: list[str | None] | None = None
    exec_buy_ok: list[bool] | None = None
    exec_sell_ok: list[bool] | None = None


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
    factors: list[FactorDef] | tuple[FactorDef, ...] = (),
) -> PanelRow | None:
    """纯计算（无 I/O）：月末或周末截面 → 因子值 + 未来收益。"""
    if len(df) < MIN_HISTORY_BARS:
        return None
    close = df["close"].astype(float)
    # 涨停判定用 qfq 相邻收盘推导：bars.change_pct 恒为 NULL（sina 主源没有
    # 「涨跌幅」列，只有东财降级分支带），直接读列会让这道护栏静默失效。
    pct_change = (close / close.shift(1) - 1.0) * 100.0
    high = df["high"].astype(float) if "high" in df.columns else None

    section = df.loc[_section_dates(df.index, freq)]
    if len(section) < 6:
        return None
    if start is not None:
        section = section[section.index >= pd.Timestamp(start)]
        if len(section) < 6:
            return None
    # 上市不足 MIN_HISTORY_BARS 根的截面不参与：df 是整段历史，只看 len(df)
    # 等于「上市满半年后回头补算」，新股首日就进池（2026-10 审计）。
    positions = close.index.get_indexer(section.index)
    section = section[positions >= MIN_HISTORY_BARS - 1]
    if len(section) < 6:
        return None
    section_ts = [
        ts
        for ts in section.index
        if is_tradable_bar(
            symbol,
            volume=section.loc[ts, "volume"] if "volume" in section.columns else None,
            change_pct=pct_change.loc[ts],
            close=close.loc[ts],
            high=high.loc[ts] if high is not None else None,
            date=ts,
        )
    ]
    if len(section_ts) < 6:
        return None

    forward: list[float | None] = []
    label_ends: list[str | None] = []
    exec_buy_ok: list[bool] = []
    exec_sell_ok: list[bool] = []
    idx_all = close.index
    for ts in section_ts:
        forward.append(trading_day_forward(close, ts, horizon))
        end_idx = int(close.index.get_loc(ts)) + horizon
        label_ends.append(close.index[end_idx].strftime("%Y-%m-%d") if end_idx < len(close) else None)
        # 执行日（下一根 bar）开盘可成交性：收盘信号次日开盘成交。
        nxt = int(idx_all.get_loc(ts)) + 1
        if nxt >= len(idx_all):
            exec_buy_ok.append(False)
            exec_sell_ok.append(False)
            continue
        nts = idx_all[nxt]
        vol = df["volume"].loc[nts] if "volume" in df.columns else None
        op = df["open"].loc[nts] if "open" in df.columns else None
        b, s = exec_day_flags(
            symbol, open_=op, prev_close=close.loc[ts], volume=vol, date=nts
        )
        exec_buy_ok.append(b)
        exec_sell_ok.append(s)

    factor_values: dict[str, list[float | None] | np.ndarray] = {}
    from mqt.expressions.evaluator import _base_namespace

    ns = _base_namespace(df)  # 共享基础命名空间：251 因子不再重复复制列
    for factor in factors:
        try:
            series = eval_factor(df, factor, list(factors), ns=ns)
            values = series.loc[section_ts]
            # 直接保留 float64 数组（缺失 = NaN），避免逐元素转 Python float。
            factor_values[factor.key] = values.to_numpy(dtype=np.float64, na_value=np.nan)
        except ValueError:
            factor_values[factor.key] = np.full(len(section_ts), np.nan)
    return PanelRow(
        symbol=symbol,
        dates=[ts.strftime("%Y-%m-%d") for ts in section_ts],
        factor_values=factor_values,
        forward_returns=forward,
        label_ends=label_ends,
        exec_buy_ok=exec_buy_ok,
        exec_sell_ok=exec_sell_ok,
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


def _read_bars_duckdb(
    db_path: str, symbols: list[str], start: str | None
) -> pd.DataFrame | None:
    """批量读 bars —— 委托数据访问层（Parquet/DuckDB/sqlite3 选择与 dtype 归一见
    mqt.data.repository；研究层不再持有 IO 细节）。"""
    from mqt.data.repository import read_bars_bulk

    return read_bars_bulk(db_path, symbols, start)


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
    """分片的行情与因子全部属于当前调用；线程和进程均无共享可变上下文。"""
    slice_symbols, factors, start, horizon, fundamental_cols, freq = args
    bars = _preload_bars(slice_symbols, start=start, fundamental_cols=fundamental_cols)
    out: list[PanelRow] = []
    for symbol in slice_symbols:
        df = bars.get(symbol)
        if df is None:
            continue
        result = _compute_panel(symbol, df, horizon, start, freq=freq, factors=factors)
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
    if workers <= 1 or len(symbols) < 50:
        return _compute_slice((symbols, list(factors), start, horizon, fundamental_cols, freq))
    else:
        n_workers = min(workers, len(symbols))
        slices = [symbols[i::n_workers] for i in range(n_workers)]
        ctx = mp.get_context("forkserver")
        tasks = [
            (slice, list(factors), start, horizon, fundamental_cols, freq)
            for slice in slices
        ]
        rows: list[PanelRow] = []
        with ctx.Pool(n_workers) as pool:
            for result in pool.map(_compute_slice, tasks):
                rows.extend(result)
    return rows


def _drop_partial_sections(frame: pd.DataFrame, freq: str) -> pd.DataFrame:
    """每个周期只保留「市场截面最完整」的那一天。

    每只股票用自己的最后一根 bar 当月截面日：月末停牌的票会落在 05-28，
    正常票在 05-31，于是同一月份出现多个只有 1~3 只股票的孤儿截面。
    这些截面会把 `split_panel` 的训练/回测边界提前（实测 2021-01 → 2021-04），
    也会以同等日期权重进入 IC 均值。只保留每期行数最多的日期即可。
    """
    if freq == "D" or frame.empty:
        return frame
    counts = frame.groupby("date").size()
    table = pd.DataFrame({"date": frame["date"].unique()})
    table["n"] = table["date"].map(counts)
    table["p"] = pd.to_datetime(table["date"]).dt.to_period("W" if freq == "W" else "M")
    keep = table.sort_values(["p", "n", "date"]).groupby("p").tail(1)["date"]
    return frame[frame["date"].isin(set(keep))].copy()


def _as_float_array(values: list[float | None] | np.ndarray) -> np.ndarray:
    if isinstance(values, np.ndarray):
        return values.astype(np.float64, copy=False)
    arr = np.empty(len(values), dtype=np.float64)
    for i, v in enumerate(values):
        arr[i] = np.nan if v is None else v
    return arr


def _rows_to_frame(rows: list[PanelRow], freq: str = "M") -> pd.DataFrame | None:
    """PanelRow 列表 → 宽表 (date, symbol, fwd_ret, <每因子一列>)。

    按列一次性组装（numpy 数组拼接 + 单个 DataFrame），避免逐股票建表再 concat
    以及逐元素 Python float 转换。
    """
    if not rows:
        return None
    dates: list[str] = []
    # 所有行都没有截面日期（空行）时与旧实现一致返回空表。
    if all(not row.dates for row in rows):
        return None
    symbols: list[str] = []
    fwd_parts: list[np.ndarray] = []
    factor_parts: dict[str, list[np.ndarray]] = {}
    has_label = any(row.label_ends is not None for row in rows)
    label_parts: list[str | None] = []
    has_exec_buy = any(row.exec_buy_ok is not None for row in rows)
    has_exec_sell = any(row.exec_sell_ok is not None for row in rows)
    buy_parts: list[np.ndarray] = []
    sell_parts: list[np.ndarray] = []
    all_have_buy = has_exec_buy and all(row.exec_buy_ok is not None for row in rows)
    all_have_sell = has_exec_sell and all(row.exec_sell_ok is not None for row in rows)
    seen_keys: list[str] = []
    for row in rows:
        m = len(row.dates)
        if m == 0:
            continue
        dates.extend(row.dates)
        symbols.extend([row.symbol] * m)
        fwd_parts.append(_as_float_array(row.forward_returns))
        if has_label:
            if row.label_ends is None:
                label_parts.extend([None] * m)
            else:
                label_parts.extend(row.label_ends)
        if has_exec_buy:
            if row.exec_buy_ok is None:
                buy_parts.append(np.full(m, np.nan))
            else:
                buy_parts.append(np.asarray(row.exec_buy_ok, dtype=bool if all_have_buy else float))
        if has_exec_sell:
            if row.exec_sell_ok is None:
                sell_parts.append(np.full(m, np.nan))
            else:
                sell_parts.append(np.asarray(row.exec_sell_ok, dtype=bool if all_have_sell else float))
        for key in row.factor_values:
            if key not in factor_parts:
                factor_parts[key] = []
                seen_keys.append(key)
    # 第二遍按统一因子键补齐缺失列，保证所有列长度 = 总行数。
    for row in rows:
        m = len(row.dates)
        if m == 0:
            continue
        values_by_key = row.factor_values
        for key in seen_keys:
            values = values_by_key.get(key)
            if values is None:
                factor_parts[key].append(np.full(m, np.nan))
            else:
                factor_parts[key].append(_as_float_array(values))
    frame: dict[str, object] = {
        "date": dates,
        "symbol": symbols,
        "fwd_ret": np.concatenate(fwd_parts),
    }
    if has_label:
        frame["label_end"] = label_parts
    if has_exec_buy:
        buy = np.concatenate(buy_parts)
        frame["exec_buy_ok"] = buy.astype(bool) if all_have_buy else buy
    if has_exec_sell:
        sell = np.concatenate(sell_parts)
        frame["exec_sell_ok"] = sell.astype(bool) if all_have_sell else sell
    for key in seen_keys:
        frame[key] = np.concatenate(factor_parts[key])
    return _drop_partial_sections(pd.DataFrame(frame), freq)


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
    - forkserver 进程池按分片读取与计算，各调用独立持有因子和行情；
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
    return _rows_to_frame(rows, freq=freq)


# ── 因子面板持久化缓存 ─────────────────────────────────────────────
# 缓存粒度 = (参数指纹, symbol)：月末截面序列，float32 BLOB 存储。
# 命中 = 参数一致 + 数据仓库未推进（universe.last_bar_date ≤ 缓存时值）；
