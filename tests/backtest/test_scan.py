"""参数扫描热力图。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.backtest.scan import scan_params


@pytest.fixture
def trending_df() -> pd.DataFrame:
    rng = np.random.default_rng(1)
    n = 400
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


def test_sma_param_scan_grid(trending_df: pd.DataFrame) -> None:
    result = scan_params(trending_df, "sma_cross", n=3)
    assert result["x_key"] == "fast"
    assert result["y_key"] == "slow"
    assert len(result["x"]) >= 2
    assert len(result["grid"]) == len(result["y"])
    assert result["n"] == len(result["x"]) * len(result["y"])
