"""因子绩效与发现测试（合成数据）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.expressions.engine import BUILTIN_FACTORS, FactorDef
from mqt.research.discovery import discover_factors
from mqt.research.factor_analysis import analyze_factor


@pytest.fixture
def df() -> pd.DataFrame:
    rng = np.random.default_rng(9)
    n = 1200
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n))))
    dates = pd.bdate_range("2021-01-04", periods=n)
    return pd.DataFrame(
        {
            "symbol": "TESTIC",
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
            "amount": rng.uniform(1e8, 1e10, n),
        }
    )


def test_analyze_factor_report(df: pd.DataFrame) -> None:
    report = analyze_factor(
        df,
        FactorDef(key="mom20", name="20日动量", expression="close / close.shift(20) - 1"),
        horizon=5,
        factors=BUILTIN_FACTORS,
    )
    assert report.ic_mean == pytest.approx(report.ic_mean)
    assert len(report.ic_series) > 20
    assert len(report.quantile_returns) == 5
    assert all("return" in q for q in report.quantile_returns)
    assert report.spread_return == pytest.approx(
        report.quantile_returns[-1]["return"] - report.quantile_returns[0]["return"]
    )


def test_analyze_insufficient_data() -> None:
    small = pd.DataFrame(
        {
            "date": pd.bdate_range("2026-01-02", periods=30).strftime("%Y-%m-%d"),
            "open": 1.0,
            "high": 1.01,
            "low": 0.99,
            "close": 1.0,
            "volume": 1e6,
            "amount": 1e8,
        }
    )
    with pytest.raises(ValueError):
        analyze_factor(
            small,
            FactorDef(key="mom20", name="m", expression="close / close.shift(20) - 1"),
            horizon=5,
        )


def test_discover_factors(df: pd.DataFrame) -> None:
    rows = discover_factors(df, horizon=5, top_n=10, factors=BUILTIN_FACTORS)
    from mqt.api.responses import DiscoveryCandidate

    for row in rows:
        DiscoveryCandidate.model_validate(row.to_dict())
    assert len(rows) > 0
    assert all(abs(r.ic_mean) >= 0.03 for r in rows)
    ics = [abs(r.ic_mean) for r in rows]
    assert ics == sorted(ics, reverse=True), "应按 |IC| 降序"
    for row in rows:
        assert "{N}" not in row.expression, "模板占位符应已替换"
        assert row.label and row.template
