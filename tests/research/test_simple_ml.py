"""简易 ML walk-forward 测试（合成数据，无网络）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.expressions.engine import BUILTIN_FACTORS
from mqt.research.simple_ml import train_ml


@pytest.fixture
def df() -> pd.DataFrame:
    rng = np.random.default_rng(12)
    n = 1100
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n))))
    dates = pd.bdate_range("2020-01-02", periods=n)
    return pd.DataFrame(
        {
            "symbol": "TESTML",
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
            "amount": rng.uniform(1e8, 1e10, n),
        }
    )


def test_train_ml_report(df: pd.DataFrame) -> None:
    report = train_ml(df, horizon=5, min_train=420, refit_every=210, factors=BUILTIN_FACTORS)
    assert -1.0 <= report.test_ic <= 1.0
    assert -1.0 <= report.lasso_test_ic <= 1.0
    assert report.beats_baseline in (True, False)
    assert len(report.importance) == len(report.features) >= 3
    assert len(report.predictions) > 100
    assert len(report.predictions) == len(report.actuals)


def test_train_ml_insufficient_data(df: pd.DataFrame) -> None:
    small = df.iloc[:200]
    with pytest.raises(ValueError, match="样本不足"):
        train_ml(small, horizon=5, min_train=504, factors=BUILTIN_FACTORS)


def test_train_ml_bad_feature(df: pd.DataFrame) -> None:
    with pytest.raises(ValueError):
        train_ml(df, features=["not_a_factor"], horizon=5, min_train=504, factors=BUILTIN_FACTORS)
