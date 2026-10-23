"""PBO / Deflated Sharpe 的合成边界测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.research.validation import (
    deflated_sharpe_ratio,
    probability_of_backtest_overfitting,
    sharpe_ratio,
)


def test_deflated_sharpe_penalises_more_trials() -> None:
    rng = np.random.default_rng(7)
    returns = rng.normal(0.008, 0.04, 240)
    one = deflated_sharpe_ratio(returns, n_trials=1, periods_per_year=12)
    many = deflated_sharpe_ratio(returns, n_trials=200, periods_per_year=12)
    assert 0.0 <= many["deflated_sharpe"] <= 1.0
    assert one["deflated_sharpe"] > many["deflated_sharpe"]
    assert many["expected_max_sharpe"] > 0


def test_deflated_sharpe_rewards_stronger_signal() -> None:
    rng = np.random.default_rng(8)
    weak = rng.normal(0.002, 0.04, 240)
    strong = rng.normal(0.02, 0.04, 240)
    assert (
        deflated_sharpe_ratio(strong, n_trials=50)["deflated_sharpe"]
        > deflated_sharpe_ratio(weak, n_trials=50)["deflated_sharpe"]
    )


def test_sharpe_and_validation_edges() -> None:
    with pytest.raises(ValueError, match="至少需要 3"):
        sharpe_ratio([0.01, 0.02])
    with pytest.raises(ValueError, match="n_trials"):
        deflated_sharpe_ratio(np.zeros(10), n_trials=0)
    flat = deflated_sharpe_ratio(np.zeros(50), n_trials=10)
    assert flat["sharpe"] == 0.0
    constant = deflated_sharpe_ratio(np.full(50, 0.01), n_trials=10)
    assert constant["deflated_sharpe"] == 0.0
    assert np.isfinite(constant["expected_max_sharpe"])


def test_pbo_detects_persistent_edge() -> None:
    rng = np.random.default_rng(9)
    t, n = 480, 12
    noise = rng.normal(0, 0.02, (t, n))
    noise[:, 0] += 0.012  # 全程稳定的真实优势
    result = probability_of_backtest_overfitting(noise, n_splits=8)
    assert 0.0 <= result["pbo"] <= 1.0
    assert result["pbo"] < 0.25
    assert result["n_trials"] == n


def test_pbo_flags_period_specific_winners() -> None:
    rng = np.random.default_rng(10)
    t, n = 480, 12
    data = rng.normal(0, 0.02, (t, n))
    for j in range(n):
        data[j * 40 : (j + 1) * 40, j] += 0.05
    result = probability_of_backtest_overfitting(data, n_splits=8)
    assert result["pbo"] > 0.9


def test_pbo_rejects_invalid_shape() -> None:
    with pytest.raises(ValueError, match="至少需要 2"):
        probability_of_backtest_overfitting(np.zeros((100, 1)))
    with pytest.raises(ValueError, match="n_splits"):
        probability_of_backtest_overfitting(pd.DataFrame(np.zeros((100, 3))), n_splits=5)
    with pytest.raises(ValueError, match="样本不足"):
        probability_of_backtest_overfitting(pd.DataFrame(np.zeros((10, 3))), n_splits=8)
