"""回测引擎单元测试：合成行情，验证绩效指标 / 交易记录 / 月度矩阵 / 基准对比。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.backtest.engine import run_backtest_on_df


@pytest.fixture
def trending_df() -> pd.DataFrame:
    rng = np.random.default_rng(1)
    n = 500
    rets = rng.normal(0.001, 0.015, n)
    close = 50 * np.exp(np.cumsum(rets))
    dates = pd.bdate_range("2023-01-02", periods=n)
    return pd.DataFrame(
        {
            "symbol": "TEST01",
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "open": close * (1 + rng.normal(0, 0.003, n)),
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 3e6, n),
        }
    )


def test_run_backtest_basic(trending_df: pd.DataFrame) -> None:
    out = run_backtest_on_df(trending_df, kind="sma_cross", params={"fast": 5, "slow": 20})
    from mqt.api.responses import BacktestResult
    from mqt.api.routes.backtests import _serialize

    BacktestResult.model_validate({**_serialize(out), "run_id": None})
    metrics = out.metrics
    for key in ("annual_return", "cum_return", "max_drawdown", "sharpe", "sortino", "calmar"):
        assert key in metrics, f"缺少指标 {key}"
    assert metrics["max_drawdown"] is not None and metrics["max_drawdown"] <= 0
    assert len(out.equity) == len(trending_df)
    assert len(out.drawdown) == len(trending_df)
    assert out.strategy_name == "双均线"
    assert out.params == {"fast": 5, "slow": 20}


def test_run_backtest_trades(trending_df: pd.DataFrame) -> None:
    out = run_backtest_on_df(trending_df, kind="sma_cross", params={"fast": 5, "slow": 20})
    assert len(out.trades) > 0, "趋势行情应产生交易"
    trade = out.trades[0]
    for key in ("entry_date", "exit_date", "entry_price", "exit_price", "pnl", "return"):
        assert key in trade


def test_run_backtest_no_signals_flat(trending_df: pd.DataFrame) -> None:
    flat = trending_df.copy()
    flat["close"] = 100.0
    flat["open"] = 100.0
    flat["high"] = 100.5
    flat["low"] = 99.5
    out = run_backtest_on_df(flat, kind="sma_cross", params={"fast": 5, "slow": 20})
    assert out.metrics["trades"] == 0
    assert out.trades == []
    # 无交易时收益近似为 0（资金闲置）
    assert abs(out.metrics["cum_return"] or 0) < 0.001


def test_monthly_matrix(trending_df: pd.DataFrame) -> None:
    out = run_backtest_on_df(trending_df, kind="momentum_breakout", params={"lookback": 20})
    assert len(out.monthly) >= 2
    row = out.monthly[0]
    assert "year" in row and len(row["months"]) == 12


def test_benchmark_alignment(trending_df: pd.DataFrame) -> None:
    bench = trending_df.copy()
    bench["close"] = trending_df["close"] * 1.05
    bench_series = pd.Series(bench["close"].values, index=pd.to_datetime(bench["date"]))
    out = run_backtest_on_df(
        trending_df,
        kind="sma_cross",
        params={"fast": 5, "slow": 20},
        benchmark=bench_series,
        benchmark_name="TEST_INDEX",
    )
    assert out.benchmark == "TEST_INDEX"
    assert len(out.benchmark_equity) > 0
    assert "excess_annual" in out.metrics


def test_close_signal_executes_at_next_open():
    from mqt.backtest.engine import run_backtest_with_signals

    df = pd.DataFrame({
        "date": pd.bdate_range("2024-01-02", periods=4),
        "symbol": "TEST", "open": [10., 20., 30., 40.], "close": [15., 25., 35., 45.],
    })
    out = run_backtest_with_signals(
        df, entries=pd.Series([True, False, False, True]),
        exits=pd.Series([False, True, False, False]),
        strategy_name="timing", fee=0, init_cash=100_000,
        # 本用例验证成交时点机制（收盘信号→次根开盘）；合成价格日涨幅超 10%
        # 会触发执行约束，约束行为由 test_executable.py 专项覆盖。
        execution_constraints=False,
    )
    assert len(out.trades) == 1
    trade = out.trades[0]
    assert trade["entry_date"] == "2024-01-03"
    assert trade["entry_price"] == 20
    assert trade["exit_date"] == "2024-01-04"
    assert trade["exit_price"] == 30
    assert out.equity[0]["value"] == 100_000
    assert out.equity[-1]["value"] == 150_000


def test_last_day_signal_cannot_trade():
    from mqt.backtest.engine import run_backtest_with_signals

    df = pd.DataFrame({"date": pd.bdate_range("2024-01-02", periods=3), "open": [10., 11., 12.], "close": [10., 11., 12.]})
    out = run_backtest_with_signals(df, entries=pd.Series([False, False, True]), exits=pd.Series([False]*3), strategy_name="last")
    assert out.trades == []
