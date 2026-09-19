"""组合优化单测。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.research.portfolio import optimize_portfolio


def _closes(n: int = 80) -> dict[str, pd.Series]:
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2024-01-02", periods=n)
    out: dict[str, pd.Series] = {}
    for i, name in enumerate(("AAA", "BBB", "CCC", "DDD")):
        rets = rng.normal(0.0005 + i * 0.0002, 0.012, n)
        out[name] = pd.Series(100 * np.exp(np.cumsum(rets)), index=idx)
    return out


def test_equal_weight_sums_to_one() -> None:
    result = optimize_portfolio(_closes(), method="equal")
    assert abs(sum(result["weights"].values()) - 1) < 1e-6
    assert set(result["weights"]) == {"AAA", "BBB", "CCC", "DDD"}


def test_max_sharpe_and_frontier_run() -> None:
    sharpe = optimize_portfolio(_closes(), method="max_sharpe", max_weight=0.5)
    assert abs(sum(sharpe["weights"].values()) - 1) < 1e-3
    front = optimize_portfolio(_closes(), method="frontier", max_weight=0.5)
    assert front["frontier"]
    for result in (sharpe, front):
        assert min(result["weights"].values()) >= 0
        assert max(result["weights"].values()) <= 0.5
        assert sum(result["weights"].values()) == pytest.approx(1, abs=1e-7)
    hrp = optimize_portfolio(_closes(), method="risk_parity")
    assert abs(sum(hrp["weights"].values()) - 1) < 1e-3


@pytest.mark.parametrize(
    "method", ["equal", "inverse_volatility", "risk_parity", "max_sharpe", "frontier"]
)
def test_infeasible_cap_is_rejected_without_relaxation(method: str) -> None:
    with pytest.raises(ValueError, match="不可行"):
        optimize_portfolio(_closes(), method=method, max_weight=0.2)


def test_inverse_volatility_redistributes_capped_weight() -> None:
    prices = _closes()
    prices["AAA"] = 100 * (prices["AAA"] / 100) ** 0.01
    result = optimize_portfolio(prices, method="inverse_volatility", max_weight=0.4)
    weights = result["weights"]
    assert weights["AAA"] == pytest.approx(0.4)
    assert max(weights.values()) <= 0.4
    assert sum(weights.values()) == pytest.approx(1)
    # 未触及上限的股票保持波动率倒数比例。
    vols = pd.DataFrame(prices).pct_change().dropna().std()
    assert weights["BBB"] / weights["CCC"] == pytest.approx(vols["CCC"] / vols["BBB"])
    assert optimize_portfolio(prices, method="risk_parity", max_weight=0.4) == result


@pytest.mark.parametrize("cap", [0, -1, 1.1, float("nan"), float("inf")])
def test_invalid_cap(cap: float) -> None:
    with pytest.raises(ValueError, match="单票上限"):
        optimize_portfolio(_closes(), max_weight=cap)


def test_zero_volatility_is_reported() -> None:
    prices = _closes()
    prices["AAA"][:] = 100
    with pytest.raises(ValueError, match="波动率"):
        optimize_portfolio(prices, method="inverse_volatility")
