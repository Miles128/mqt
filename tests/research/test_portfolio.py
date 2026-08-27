"""组合优化单测。"""

from __future__ import annotations

import numpy as np
import pandas as pd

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
    hrp = optimize_portfolio(_closes(), method="risk_parity")
    assert abs(sum(hrp["weights"].values()) - 1) < 1e-3
