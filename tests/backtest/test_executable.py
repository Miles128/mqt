"""执行约束原语测试：信号顺延与整手股数。"""

from __future__ import annotations

import pandas as pd

from mqt.backtest.executable import defer_signals, lot_share_counts


def _s(flags: list[bool]) -> pd.Series:
    return pd.Series(flags, dtype=bool)


def test_entry_deferred_to_next_tradable_day() -> None:
    entries = _s([True, False, False])
    exits = _s([False, False, False])
    can_buy = _s([False, True, True])
    can_sell = _s([True, True, True])
    e, x = defer_signals(entries, exits, can_buy, can_sell)
    assert e.tolist() == [False, True, False]
    assert not x.any()


def test_entry_dropped_after_max_wait() -> None:
    entries = _s([True, False, False, False, False])
    can_buy = _s([False, False, False, False, True])  # 第 5 天才可买，超 3 天
    can_sell = _s([True] * 5)
    e, _ = defer_signals(entries, _s([False] * 5), can_buy, can_sell, max_wait=3)
    assert not e.any()


def test_entry_survives_within_max_wait() -> None:
    entries = _s([True, False, False, False])
    can_buy = _s([False, False, False, True])  # 第 4 天可买，恰好在 3 天等待内
    e, _ = defer_signals(entries, _s([False] * 4), can_buy, _s([True] * 4))
    assert e.tolist() == [False, False, False, True]


def test_exit_deferred_on_limit_down() -> None:
    entries = _s([False] * 4)
    exits = _s([False, True, False, False])
    can_buy = _s([True] * 4)
    can_sell = _s([True, False, False, True])
    _, x = defer_signals(entries, exits, can_buy, can_sell)
    assert x.tolist() == [False, False, False, True]


def test_lot_share_counts_rounds_down_to_lot() -> None:
    idx = pd.bdate_range("2024-01-02", periods=3)
    equity = pd.Series([100_000.0, 102_000.0, 104_000.0], index=idx)
    open_ = pd.Series([30.0, 30.0, 30.0], index=idx)
    shares = lot_share_counts(equity, open_)
    # 首日用首行权益：100000/30 = 3333 股 → 3300；第 3 日用第 2 日权益 102000/30 = 3400
    assert shares.tolist() == [3300, 3300, 3400]


def test_lot_share_counts_zero_when_cannot_afford() -> None:
    idx = pd.bdate_range("2024-01-02", periods=2)
    equity = pd.Series([1_000.0, 1_000.0], index=idx)
    open_ = pd.Series([20.0, 20.0], index=idx)  # 一手 2000 > 1000
    assert lot_share_counts(equity, open_).tolist() == [0, 0]


def _frame(opens: list[float], closes: list[float], symbol: str = "600000") -> pd.DataFrame:
    n = len(opens)
    return pd.DataFrame(
        {
            "date": pd.bdate_range("2024-01-02", periods=n),
            "symbol": symbol,
            "open": opens,
            "high": [max(o, c) * 1.01 for o, c in zip(opens, closes)],
            "low": [min(o, c) * 0.99 for o, c in zip(opens, closes)],
            "close": closes,
            "volume": [1e6] * n,
        }
    )


def test_engine_defers_entry_on_limit_up_open() -> None:
    from mqt.backtest.engine import run_backtest_with_signals

    # 第 2 根开盘 +10%（10→11），entry 信号原在第 1 根（执行日=第 2 根）→ 顺延到第 3 根
    df = _frame([10.0, 11.0, 11.0, 11.0], [10.0, 11.0, 11.0, 11.0])
    out = run_backtest_with_signals(
        df,
        entries=pd.Series([True, False, False, False]),
        exits=pd.Series([False, False, False, True]),
        strategy_name="limit-up",
        fee=0,
        init_cash=100_000,
    )
    assert len(out.trades) == 1
    assert out.trades[0]["entry_date"] == str(df["date"].iloc[2])[:10]


def test_engine_lot_rounding() -> None:
    from mqt.backtest.engine import run_backtest_with_signals

    df = _frame([30.0, 30.0, 30.0], [30.0, 30.0, 30.0])
    out = run_backtest_with_signals(
        df,
        entries=pd.Series([True, False, False]),
        exits=pd.Series([False, False, True]),
        strategy_name="lot",
        fee=0,
        init_cash=100_000,
    )
    trade = out.trades[0]
    assert trade["size"] == 3300  # floor(100000/30/100)*100
    assert out.equity[-1]["value"] == 100_000  # 30 元买入卖出，无费用无盈亏


def test_engine_constraints_disabled_keeps_old_behavior() -> None:
    from mqt.backtest.engine import run_backtest_with_signals

    df = _frame([10.0, 11.0, 11.0, 11.0], [10.0, 11.0, 11.0, 11.0])
    out = run_backtest_with_signals(
        df,
        entries=pd.Series([True, False, False, False]),
        exits=pd.Series([False, False, False, True]),
        strategy_name="off",
        fee=0,
        init_cash=100_000,
        execution_constraints=False,
    )
    assert out.execution_constraints is False
    assert out.trades[0]["entry_date"] == str(df["date"].iloc[1])[:10]
