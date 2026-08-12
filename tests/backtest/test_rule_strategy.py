"""规则策略（表达式）回测测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.backtest.engine import run_backtest_on_df


@pytest.fixture
def df() -> pd.DataFrame:
    rng = np.random.default_rng(2)
    n = 400
    close = pd.Series(50 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n))))
    dates = pd.bdate_range("2023-01-02", periods=n)
    return pd.DataFrame(
        {
            "symbol": "TEST02",
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 3e6, n),
        }
    )


def test_rule_strategy_backtest(df: pd.DataFrame) -> None:
    out = run_backtest_on_df(
        df,
        kind="rule",
        params={
            "entry_expr": "cross_up(sma(close, 5), sma(close, 20))",
            "exit_expr": "cross_down(sma(close, 5), sma(close, 20))",
        },
    )
    assert out.strategy_name == "自定义规则策略"
    assert out.metrics["trades"] > 0
    for key in ("annual_return", "max_drawdown", "sharpe"):
        assert key in out.metrics


def test_rule_strategy_never_triggered(df: pd.DataFrame) -> None:
    out = run_backtest_on_df(
        df,
        kind="rule",
        params={"entry_expr": "close > close * 2", "exit_expr": "close < close"},
    )
    assert out.metrics["trades"] == 0


def test_rule_strategy_bad_expression(df: pd.DataFrame) -> None:
    with pytest.raises(ValueError):
        run_backtest_on_df(
            df,
            kind="rule",
            params={"entry_expr": "close > not_a_thing", "exit_expr": "close < close"},
        )
