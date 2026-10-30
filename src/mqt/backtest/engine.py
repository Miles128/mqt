"""回测引擎：vectorbt 向量化回测 + empyrical 绩效 + 沪深300 基准对比。

不自己造回测轮子——只做编排：仓库取数 → 策略信号 → vectorbt 组合 → 绩效提炼。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import vectorbt as vbt
from empyrical import (
    annual_return,
    calmar_ratio,
    max_drawdown,
    sharpe_ratio,
    sortino_ratio,
)

from mqt.backtest.executable import defer_signals, lot_share_counts
from mqt.research.tradable import exec_day_flags, limit_up_threshold

logger = logging.getLogger(__name__)

TRADING_DAYS = 252


@dataclass
class BacktestOut:
    symbol: str
    kind: str
    strategy_name: str
    params: dict[str, Any]
    start: date | None
    end: date | None
    fee: float
    slippage: float
    init_cash: float
    benchmark: str | None
    metrics: dict[str, float | int | None]
    equity: list[dict[str, float | str]]
    benchmark_equity: list[dict[str, float | str]] = field(default_factory=list)
    drawdown: list[dict[str, float | str]] = field(default_factory=list)
    monthly: list[dict[str, object]] = field(default_factory=list)
    trades: list[dict[str, object]] = field(default_factory=list)
    execution_constraints: bool = False


def _to_returns_series(equity: pd.Series) -> pd.Series:
    returns = equity.pct_change().dropna()
    return returns


def _metrics_from_returns(returns: pd.Series) -> dict[str, float | None]:
    if len(returns) < 2:
        return {
            "annual_return": None,
            "cum_return": None,
            "max_drawdown": None,
            "sharpe": None,
            "sortino": None,
            "calmar": None,
            "volatility": None,
        }
    ann = annual_return(returns)
    cum = (1 + returns).prod() - 1
    mdd = max_drawdown(returns)
    sharpe = sharpe_ratio(returns)
    sortino = sortino_ratio(returns)
    calmar = calmar_ratio(returns)
    return {
        "annual_return": round(float(ann), 4) if ann == ann else None,
        "cum_return": round(float(cum), 4),
        "max_drawdown": round(float(mdd), 4) if mdd == mdd else None,
        "sharpe": round(float(sharpe), 4) if sharpe == sharpe else None,
        "sortino": round(float(sortino), 4) if sortino == sortino else None,
        "calmar": round(float(calmar), 4) if calmar == calmar else None,
        "volatility": round(float(returns.std() * np.sqrt(TRADING_DAYS)), 4),
    }


def _trade_stats(pf: vbt.Portfolio) -> dict[str, float | int | None]:
    trades = pf.trades
    count = int(trades.count())
    if count == 0:
        return {"trades": 0, "win_rate": None, "profit_factor": None, "avg_trade_return": None}
    win_rate = float(trades.win_rate())
    avg_ret = float(trades.returns.mean()) if hasattr(trades.returns, "mean") else None
    try:
        profit_factor = float(trades.profit_factor())
        if profit_factor != profit_factor or profit_factor == float("inf"):
            profit_factor = None
    except Exception:  # noqa: BLE001
        profit_factor = None
    return {
        "trades": count,
        "win_rate": round(win_rate, 4),
        "profit_factor": round(profit_factor, 4) if profit_factor is not None else None,
        "avg_trade_return": round(avg_ret, 4)
        if avg_ret is not None and avg_ret == avg_ret
        else None,
    }


def _trade_records(pf: vbt.Portfolio, index: pd.DatetimeIndex) -> list[dict[str, object]]:
    """vbt 0.28 的 records_readable 用 Timestamp 列（Entry Timestamp 等）。"""
    try:
        records = pf.trades.records_readable
    except Exception:  # noqa: BLE001
        return []
    if records is None or records.empty:
        return []

    def _date(row: pd.Series) -> str | None:
        for col in ("Entry Timestamp", "entry_date"):
            if col in row:
                return _fmt_ts(row[col])
        return None

    def _exit_date(row: pd.Series) -> str | None:
        for col in ("Exit Timestamp", "exit_date"):
            if col in row:
                return _fmt_ts(row[col])
        return None

    def _val(row: pd.Series, *names: str, default: object = None) -> object:
        for col in names:
            if col in row:
                value = row[col]
                try:
                    if isinstance(value, float) and value != value:  # NaN
                        return default
                except TypeError:
                    pass
                return value
        return default

    trades: list[dict[str, object]] = []
    for _, row in records.iterrows():
        try:
            entry_date = _date(row)
            exit_date = _exit_date(row)
            if entry_date is None and "entry_idx" in row:
                entry_date = index[int(row["entry_idx"])].strftime("%Y-%m-%d")
            if exit_date is None and "exit_idx" in row:
                exit_date = index[int(row["exit_idx"])].strftime("%Y-%m-%d")
            trades.append(
                {
                    "entry_date": entry_date,
                    "exit_date": exit_date,
                    "direction": str(_val(row, "direction", "Direction", default="Long")),
                    "entry_price": round(
                        float(_val(row, "entry_price", "Avg Entry Price", default=0.0)), 3
                    ),
                    "exit_price": round(
                        float(_val(row, "exit_price", "Avg Exit Price", default=0.0)), 3
                    ),
                    "size": round(float(_val(row, "size", "Size", default=0.0)), 4),
                    "pnl": round(float(_val(row, "pnl", "PnL", default=0.0)), 2),
                    "return": round(float(_val(row, "return", "Return", default=0.0)) * 100, 2),
                    "duration": int(_val(row, "duration", default=0)),
                }
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("交易记录解析跳过: %s", exc)
            continue
    return trades


def _fmt_ts(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    text = str(value)[:10]
    return text if len(text) == 10 else None


def _monthly_matrix(returns: pd.Series) -> list[dict[str, object]]:
    if len(returns) < 2:
        return []
    df = pd.DataFrame({"ret": returns})
    df["year"] = df.index.year
    df["month"] = df.index.month
    pivot = df.pivot_table(
        index="year", columns="month", values="ret", aggfunc=lambda s: (1 + s).prod() - 1
    ).reindex(columns=range(1, 13))
    rows: list[dict[str, object]] = []
    for year, row in pivot.iterrows():
        rows.append(
            {"year": int(year), "months": [None if pd.isna(v) else round(float(v), 4) for v in row]}
        )
    return rows


def _run_common(
    df: pd.DataFrame,
    *,
    entries: pd.Series,
    exits: pd.Series,
    strategy_name: str,
    kind: str,
    params: dict[str, Any],
    fee: float,
    slippage: float,
    init_cash: float,
    benchmark: pd.Series | None,
    benchmark_name: str | None,
    execution_constraints: bool = True,
) -> BacktestOut:
    """回测公共流程：信号已就绪（策略信号或外部信号）。"""
    index = pd.to_datetime(df["date"])
    df_idx = df.set_index(index)
    # 所有信号视为当日收盘后可知，下一根日线开盘成交。
    entries = pd.Series(entries.to_numpy(), index=df_idx.index).fillna(False).astype(bool).shift(1, fill_value=False)
    exits = pd.Series(exits.to_numpy(), index=df_idx.index).fillna(False).astype(bool).shift(1, fill_value=False)

    symbol = str(df["symbol"].iloc[0]) if "symbol" in df.columns else ""
    lots_active = (
        execution_constraints
        and bool(symbol)
        and limit_up_threshold(symbol) is not None
    )
    if execution_constraints:
        entries, exits = _apply_execution_constraints(df_idx, symbol, entries, exits)

    close = df_idx["close"].astype(float)

    def _build_pf(
        e: pd.Series, x: pd.Series, size: np.ndarray | None = None
    ) -> vbt.Portfolio:
        kwargs: dict[str, Any] = {}
        if size is not None:
            # vbt 0.28 无 Shares 口径，且 Amount 是「资产单元数」不是钱：
            # 整手金额走 Value（现金），金额/价 = 整手股数。
            kwargs["size"] = size
            kwargs["size_type"] = "value"
        return vbt.Portfolio.from_signals(
            close,
            entries=e,
            exits=x,
            price=df_idx["open"].astype(float),
            fees=fee,
            slippage=slippage,
            freq="D",
            init_cash=init_cash,
            **kwargs,
        )

    pf = _build_pf(entries, exits)
    equity = pf.value()
    if not isinstance(equity, pd.Series):
        equity = equity.iloc[:, 0]
    equity = equity.rename("equity")

    if lots_active:
        # 两遍收敛：第一遍权益估算逐 bar 整手股数，第二遍按股数精算。
        open_ = df_idx["open"].astype(float)
        shares = lot_share_counts(equity, open_)
        entries = entries & (shares > 0)  # 买不起一手的信号作废
        if bool(entries.any()):
            notional = (shares * open_).to_numpy(dtype=float)
            pf = _build_pf(entries, exits, size=notional)
            equity = pf.value()
            if not isinstance(equity, pd.Series):
                equity = equity.iloc[:, 0]
            equity = equity.rename("equity")

    returns = _to_returns_series(equity)
    metrics = _metrics_from_returns(returns)
    metrics.update(_trade_stats(pf))

    drawdown = (equity / equity.cummax() - 1).rename("dd")
    equity_rows = [
        {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 2)} for ts, v in equity.items()
    ]
    dd_rows = [
        {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 4)} for ts, v in drawdown.items()
    ]

    benchmark_equity: list[dict[str, float | str]] = []
    if benchmark is not None and len(benchmark) > 2:
        bench = (
            benchmark.loc[benchmark.index >= equity.index.min()]
            / benchmark.loc[benchmark.index >= equity.index.min()].iloc[0]
            * init_cash
        )
        benchmark_equity = [
            {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 2)}
            for ts, v in bench.items()
        ]
        common = returns.index.intersection(benchmark.pct_change().dropna().index)
        if len(common) > 2:
            bench_returns = benchmark.pct_change().dropna().loc[common]
            str_returns = returns.loc[common]
            metrics["benchmark_annual_return"] = _metrics_from_returns(bench_returns)[
                "annual_return"
            ]
            metrics["excess_annual"] = round(
                float(annual_return(str_returns) - annual_return(bench_returns)), 4
            )
            corr = str_returns.corr(bench_returns)
            metrics["correlation"] = round(float(corr), 4) if corr == corr else None

    return BacktestOut(
        symbol=df["symbol"].iloc[0] if "symbol" in df.columns else "",
        kind=kind,
        strategy_name=strategy_name,
        params=params,
        start=index.min().date(),
        end=index.max().date(),
        fee=fee,
        slippage=slippage,
        init_cash=init_cash,
        benchmark=benchmark_name,
        metrics=metrics,
        equity=equity_rows,
        benchmark_equity=benchmark_equity,
        drawdown=dd_rows,
        monthly=_monthly_matrix(returns),
        trades=_trade_records(pf, index),
        execution_constraints=execution_constraints,
    )


def _apply_execution_constraints(
    df_idx: pd.DataFrame,
    symbol: str,
    entries: pd.Series,
    exits: pd.Series,
) -> tuple[pd.Series, pd.Series]:
    """执行日约束：涨跌停/停牌不可成交的信号顺延（最多 3 天）。

    港股（limit_up_threshold 为 None）与缺 symbol 的帧跳过。can_buy/can_sell
    按执行日（信号所在 bar，即原信号日的下一根）开盘价相对前收判定。
    """
    if not symbol or limit_up_threshold(symbol) is None:
        return entries, exits
    open_ = df_idx["open"].astype(float)
    prev_close = df_idx["close"].astype(float).shift(1)
    volume = df_idx["volume"].astype(float) if "volume" in df_idx.columns else None
    can_buy: list[bool] = []
    can_sell: list[bool] = []
    for i, ts in enumerate(df_idx.index):
        vol = volume.iloc[i] if volume is not None else None
        b, s = exec_day_flags(
            symbol,
            open_=open_.iloc[i],
            prev_close=prev_close.iloc[i],
            volume=vol,
            date=ts,
        )
        can_buy.append(b)
        can_sell.append(s)
    return defer_signals(
        entries,
        exits,
        pd.Series(can_buy, index=df_idx.index),
        pd.Series(can_sell, index=df_idx.index),
    )


def run_backtest_with_signals(
    df: pd.DataFrame,
    *,
    entries: pd.Series,
    exits: pd.Series,
    strategy_name: str,
    kind: str = "custom",
    params: dict[str, Any] | None = None,
    fee: float = 0.0003,
    slippage: float = 0.0,
    init_cash: float = 100_000.0,
    benchmark: pd.Series | None = None,
    benchmark_name: str | None = None,
    execution_constraints: bool = True,
) -> BacktestOut:
    """预计算信号直接回测（ML 预测信号等外部信号源）。"""
    return _run_common(
        df,
        entries=entries,
        exits=exits,
        strategy_name=strategy_name,
        kind=kind,
        params=params or {},
        fee=fee,
        slippage=slippage,
        init_cash=init_cash,
        benchmark=benchmark,
        benchmark_name=benchmark_name,
        execution_constraints=execution_constraints,
    )


def run_backtest_on_df(
    df: pd.DataFrame,
    *,
    kind: str,
    params: dict[str, Any] | None = None,
    factors: list[Any] | None = None,
    fee: float = 0.0003,
    slippage: float = 0.0,
    init_cash: float = 100_000.0,
    benchmark: pd.Series | None = None,
    benchmark_name: str | None = None,
    execution_constraints: bool = True,
) -> BacktestOut:
    """核心回测：输入日线 DataFrame + 策略，输出完整结果。测试用合成数据直接调此函数。"""
    from mqt.strategies import get_strategy

    strategy = get_strategy(kind)
    merged = strategy.merge_params(params)
    index = pd.to_datetime(df["date"])
    df_idx = df.set_index(index)

    entries, exits = strategy.signal(df_idx, merged, factors)
    return _run_common(
        df,
        entries=entries,
        exits=exits,
        strategy_name=strategy.name,
        kind=kind,
        params=merged,
        fee=fee,
        slippage=slippage,
        init_cash=init_cash,
        benchmark=benchmark,
        benchmark_name=benchmark_name,
        execution_constraints=execution_constraints,
    )
