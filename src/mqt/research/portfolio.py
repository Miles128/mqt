"""组合优化：等权 / 风险平价（波动倒数） / 最大夏普 / 有效前沿采样。"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _price_frame(closes: dict[str, pd.Series]) -> pd.DataFrame:
    frame = pd.DataFrame(closes).dropna(how="any")
    if frame.shape[1] < 2 or len(frame) < 40:
        raise ValueError("价格样本不足：至少 2 只股票、40 个交易日重叠")
    return frame


def optimize_portfolio(
    closes: dict[str, pd.Series],
    *,
    method: str = "equal",
    max_weight: float = 0.25,
) -> dict[str, object]:
    prices = _price_frame(closes)
    symbols = list(prices.columns)
    n = len(symbols)
    cap = min(max(max_weight, 1.0 / n), 1.0)

    if method == "equal":
        weights = {s: round(1.0 / n, 6) for s in symbols}
        return {"method": method, "weights": weights, "frontier": []}

    from pypfopt import EfficientFrontier, expected_returns, risk_models

    if method == "risk_parity":
        vols = prices.pct_change().dropna().std().replace(0, np.nan)
        inv = 1.0 / vols
        inv = inv.fillna(0)
        total = float(inv.sum())
        if total <= 0:
            raise ValueError("波动率无效，无法做风险平价")
        weights = {s: round(float(inv[s] / total), 6) for s in symbols}
        return {"method": method, "weights": weights, "frontier": []}

    mu = expected_returns.mean_historical_return(prices)
    cov = risk_models.sample_cov(prices)
    ef = EfficientFrontier(mu, cov, weight_bounds=(0.0, cap))
    if method == "max_sharpe":
        ef.max_sharpe()
        cleaned = ef.clean_weights()
        weights = {s: round(float(cleaned.get(s, 0.0)), 6) for s in symbols}
        return {"method": method, "weights": weights, "frontier": []}
    if method != "frontier":
        raise ValueError(f"未知方法: {method}")

    frontier: list[dict[str, object]] = []
    targets = mu.quantile([0.2, 0.35, 0.5, 0.65, 0.8]).to_list()
    for target in targets:
        point = EfficientFrontier(mu, cov, weight_bounds=(0.0, cap))
        try:
            point.efficient_return(float(target))
            perf = point.portfolio_performance()
            frontier.append(
                {
                    "target": round(float(target), 4),
                    "annual_return": round(float(perf[0]), 4),
                    "volatility": round(float(perf[1]), 4),
                    "sharpe": round(float(perf[2]), 4),
                }
            )
        except Exception:  # noqa: BLE001
            continue
    ef.max_sharpe()
    cleaned = ef.clean_weights()
    weights = {s: round(float(cleaned.get(s, 0.0)), 6) for s in symbols}
    return {"method": method, "weights": weights, "frontier": frontier}
