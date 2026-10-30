"""回测引擎封装：仓库取数 → run_backtest_on_df（基准 000300 自动补齐）。"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy.orm import Session

from mqt.backtest.engine import (
    BacktestOut,
    run_backtest_on_df,
    run_backtest_with_signals,
)
from mqt.data.warehouse import get_bars, refill_symbol, symbol_status
from mqt.db.models import BacktestRun, MlModel, MlPrediction
from mqt.expressions.registry import all_factor_defs

logger = logging.getLogger(__name__)

_BENCHMARK_MAX_STALE_DAYS = 3  # 基准数据容差：周末/节假日不误判过期


def _bars_to_df(bars: list[dict[str, object]]) -> pd.DataFrame:
    df = pd.DataFrame(bars)
    if df.empty:
        raise ValueError("仓库无此标的日线，请先刷新数据")
    return df


def _benchmark_series(
    db: Session, benchmark: str | None, start: date | None
) -> tuple[pd.Series | None, str | None]:
    if not benchmark:
        return None, None
    try:
        status = symbol_status(db, benchmark)
        last_text = status["last_date"] if status else None
        needs_refresh = last_text is None or date.fromisoformat(
            last_text
        ) < date.today() - timedelta(days=_BENCHMARK_MAX_STALE_DAYS)
        if needs_refresh:
            status = refill_symbol(db, benchmark)["status"]
        if status is None:
            return None, benchmark
        bench_bars = get_bars(db, benchmark, start=start)
        df = _bars_to_df(bench_bars)
        series = pd.Series(df["close"].astype(float).values, index=pd.to_datetime(df["date"]))
        return series, benchmark
    except Exception as exc:  # noqa: BLE001
        logger.warning("基准 %s 获取失败: %s", benchmark, exc)
        return None, benchmark


def run_backtest(
    db: Session,
    symbol: str,
    kind: str,
    params: dict[str, Any] | None,
    *,
    start: date | None = None,
    end: date | None = None,
    fee: float = 0.0003,
    slippage: float = 0.0,
    init_cash: float = 100_000.0,
    benchmark: str | None = "000300",
    execution_constraints: bool = True,
) -> BacktestOut:
    bars = get_bars(db, symbol, start=start, end=end)
    df = _bars_to_df(bars)
    from mqt.data.fundamental import enrich_fundamental_columns

    df = enrich_fundamental_columns(db, df, symbol)
    bench, bench_name = _benchmark_series(db, benchmark, start)
    if kind == "ml":
        return _run_ml_backtest(
            db, df, params, fee, slippage, init_cash, bench, bench_name, execution_constraints
        )
    factors = all_factor_defs(db)
    return run_backtest_on_df(
        df,
        kind=kind,
        params=params,
        factors=factors,
        fee=fee,
        slippage=slippage,
        init_cash=init_cash,
        benchmark=bench,
        benchmark_name=bench_name,
        execution_constraints=execution_constraints,
    )


def _run_ml_backtest(
    db: Session,
    df: pd.DataFrame,
    params: dict[str, Any] | None,
    fee: float,
    slippage: float,
    init_cash: float,
    bench: pd.Series | None,
    bench_name: str | None,
    execution_constraints: bool = True,
) -> BacktestOut:
    """ML 信号回测：读 walk-forward 预测 → 阈值交叉信号（无前视）。"""
    from sqlalchemy import select

    model_id = int((params or {}).get("model_id", 0))
    entry_pct = float((params or {}).get("entry_pct", 60))
    exit_pct = float((params or {}).get("exit_pct", 40))
    model = db.get(MlModel, model_id)
    if model is None:
        raise ValueError(f"ML 模型 {model_id} 不存在，请先训练")
    rows = db.scalars(
        select(MlPrediction)
        .where(MlPrediction.model_id == model_id, MlPrediction.symbol == model.symbol)
        .order_by(MlPrediction.date.asc())
    ).all()
    if not rows:
        raise ValueError("模型无预测记录")
    index = pd.to_datetime(df["date"])
    pred = pd.Series([r.pred for r in rows], index=pd.to_datetime([r.date for r in rows]))
    pred = pred.reindex(index)
    high = float(pred.quantile(entry_pct / 100))
    low = float(pred.quantile(exit_pct / 100))
    entries = (pred > high) & (pred.shift(1) <= high)
    exits = (pred < low) & (pred.shift(1) >= low)
    return run_backtest_with_signals(
        df,
        entries=entries.fillna(False),
        exits=exits.fillna(False),
        strategy_name=f"ML {model.name}",
        kind="ml",
        params={"model_id": model_id, "entry_pct": entry_pct, "exit_pct": exit_pct},
        fee=fee,
        slippage=slippage,
        init_cash=init_cash,
        benchmark=bench,
        benchmark_name=bench_name,
        execution_constraints=execution_constraints,
    )


def save_run(
    db: Session,
    *,
    symbol: str,
    kind: str,
    name: str,
    params: dict[str, Any],
    start: date | None,
    end: date | None,
    fee: float,
    slippage: float,
    metrics: dict[str, object],
) -> BacktestRun:
    run = BacktestRun(
        symbol=symbol,
        kind=kind,
        strategy_name=name,
        params=params,
        start=start,
        end=end,
        fee=fee,
        slippage=slippage,
        metrics=metrics,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def list_runs(db: Session, limit: int = 20, offset: int = 0) -> list[BacktestRun]:
    from sqlalchemy import select

    rows = db.scalars(
        select(BacktestRun)
        .order_by(BacktestRun.updated_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows)


def count_runs(db: Session) -> int:
    """回测历史总数（分页用）。"""
    from sqlalchemy import func, select

    return int(db.scalar(select(func.count()).select_from(BacktestRun)) or 0)
