"""内置策略信号单元测试：合成行情（趋势段 + 震荡段），无网络依赖。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pandas_ta as ta
import pytest

from mqt.strategies import BUILTIN_STRATEGIES, get_strategy


def make_bars(n: int = 400, seed: int = 42, drift: float = 0.0004) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, 0.02, n)
    close = 100 * np.exp(np.cumsum(rets))
    high = close * (1 + rng.uniform(0.0, 0.015, n))
    low = close * (1 - rng.uniform(0.0, 0.015, n))
    open_ = close * (1 + rng.normal(0, 0.005, n))
    dates = pd.bdate_range("2022-01-03", periods=n)
    return pd.DataFrame(
        {
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
        }
    )


@pytest.mark.parametrize("kind", [s.kind for s in BUILTIN_STRATEGIES])
def test_signal_shapes_and_types(kind: str) -> None:
    df = make_bars()
    df_idx = df.set_index(pd.to_datetime(df["date"]))
    strategy = get_strategy(kind)
    entries, exits = strategy.signal(df_idx, strategy.defaults())
    assert isinstance(entries, pd.Series) and isinstance(exits, pd.Series)
    assert len(entries) == len(df_idx) and len(exits) == len(df_idx)
    assert entries.dtype == bool and exits.dtype == bool
    assert entries.sum() > 0 or exits.sum() > 0, f"{kind} 应在合成行情中产生信号"


def test_sma_cross_no_signals_in_flat_market() -> None:
    flat = make_bars(seed=7)
    flat["close"] = 100.0
    flat["open"] = 100.0
    flat["high"] = 100.5
    flat["low"] = 99.5
    df_idx = flat.set_index(pd.to_datetime(flat["date"]))
    entries, exits = get_strategy("sma_cross").signal(df_idx, {"fast": 5, "slow": 20})
    assert entries.sum() == 0 and exits.sum() == 0


def test_macd_indicator_columns() -> None:
    df = make_bars()
    macd = ta.macd(df["close"], fast=12, slow=26, signal=9)
    assert len(macd.columns) == 3
