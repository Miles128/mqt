"""组合优化：等权 / 波动率倒数加权 / 最大夏普 / 有效前沿采样。"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _price_frame(closes: dict[str, pd.Series]) -> pd.DataFrame:
    frame = pd.DataFrame(closes).dropna(how="any")
    if frame.shape[1] < 2 or len(frame) < 40:
        raise ValueError("价格样本不足：至少 2 只股票、40 个交易日重叠")
    if not np.isfinite(frame.to_numpy()).all() or (frame <= 0).any().any():
        raise ValueError("价格必须为有限正数")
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
    cap = float(max_weight)
    if not np.isfinite(cap) or not 0 < cap <= 1:
        raise ValueError("单票上限必须在 (0, 1] 内")
    if n * cap < 1 - 1e-12:
        raise ValueError(f"单票上限 {cap:.2%} 对 {n} 只股票不可行，至少需要 {1 / n:.2%}")
    if method == "risk_parity":  # 兼容旧客户端；此算法不是等风险贡献。
        method = "inverse_volatility"

    if method == "equal":
        weights = {s: 1.0 / n for s in symbols}
        return {"method": method, "weights": weights, "frontier": []}

    if method == "inverse_volatility":
        vols = prices.pct_change().dropna().std()
        if not np.isfinite(vols).all() or (vols <= 0).any():
            raise ValueError("波动率必须为有限正数，无法计算倒数权重")
        inv = 1.0 / vols.to_numpy()
        allocation = np.zeros(n)
        free = np.ones(n, dtype=bool)
        remaining = 1.0
        while free.any():
            proposed = remaining * inv[free] / inv[free].sum()
            capped = proposed > cap
            if not capped.any():
                allocation[free] = proposed
                break
            indices = np.flatnonzero(free)[capped]
            allocation[indices] = cap
            free[indices] = False
            remaining = 1.0 - allocation.sum()
        weights = dict(zip(symbols, allocation.tolist(), strict=True))
        return {"method": method, "weights": weights, "frontier": []}

    if method not in {"max_sharpe", "frontier"}:
        raise ValueError(f"未知方法: {method}")
    from pypfopt import EfficientFrontier, expected_returns, risk_models

    mu = expected_returns.mean_historical_return(prices)
    cov = risk_models.sample_cov(prices)
    ef = EfficientFrontier(mu, cov, weight_bounds=(0.0, cap))
    if method == "max_sharpe":
        ef.max_sharpe()
        weights = _solver_weights(symbols, ef.weights, cap)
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
    weights = _solver_weights(symbols, ef.weights, cap)
    return {"method": method, "weights": weights, "frontier": frontier}


def _solver_weights(symbols: list[str], values: np.ndarray, cap: float) -> dict[str, float]:
    """拒绝不满足约束的求解结果，保留精度避免 clean_weights 的舍入误差。"""
    if (
        not np.isfinite(values).all()
        or abs(values.sum() - 1) > 1e-7
        or values.min() < -1e-7
        or values.max() > cap + 1e-7
    ):
        raise ValueError("优化结果未满足单票上限或总权重约束")
    return dict(zip(symbols, np.clip(values, 0, cap).tolist(), strict=True))
