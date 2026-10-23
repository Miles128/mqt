"""回测可信度工具：Deflated Sharpe 与 PBO（CSCV）。

单条净值曲线的高夏普不等于可复现的 alpha：试验次数越多、收益分布越偏，
"最好那条"越可能只是选择偏差。本模块提供两项独立于策略实现的验收统计：

- Deflated Sharpe Ratio（Bailey & López de Prado）：在给定试验次数与
  非正态矩下，观测夏普高于"纯噪声下最大夏普"的概率；
- Probability of Backtest Overfitting（CSCV）：把收益矩阵切成多段，
  反复用一半区间选最优策略，看另一半区间的排名是否跌到中位数以下。

两者都不替代样本外回测，只用于给已有多组试验结果加一道选择偏差折扣。
"""

from __future__ import annotations

import math
from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import norm

EULER_GAMMA = 0.5772156649015329


def _clean_returns(returns: pd.Series | np.ndarray | list[float]) -> np.ndarray:
    arr = np.asarray(returns, dtype=float).reshape(-1)
    arr = arr[np.isfinite(arr)]
    if arr.size < 3:
        raise ValueError("收益序列至少需要 3 个有效样本")
    return arr


def sharpe_ratio(returns: pd.Series | np.ndarray | list[float], *, periods_per_year: int = 12) -> float:
    """年化夏普（无风险利率按 0 处理）。"""
    arr = _clean_returns(returns)
    std = float(arr.std(ddof=1))
    if std <= 0:
        return 0.0
    return float(arr.mean() / std * math.sqrt(max(1, periods_per_year)))


def deflated_sharpe_ratio(
    returns: pd.Series | np.ndarray | list[float],
    *,
    n_trials: int = 1,
    trial_sharpe_std: float | None = None,
    periods_per_year: int = 12,
) -> dict[str, float | int]:
    """Deflated Sharpe Ratio。

    returns 为单条策略的逐期收益（与 periods_per_year 对齐）。
    n_trials 为研究者实际尝试过的独立策略/参数数量；trial_sharpe_std 为这些
    试验夏普的标准差，缺省用 1/sqrt(T)（零均值独立试验的保守近似）。
    """
    if n_trials < 1:
        raise ValueError("n_trials 必须 >= 1")
    arr = _clean_returns(returns)
    n = arr.size
    std = float(arr.std(ddof=1))
    sr = float(arr.mean() / std) if std > 0 else 0.0
    sr_std = float(trial_sharpe_std) if trial_sharpe_std is not None else 1.0 / math.sqrt(n)
    sr_std = max(sr_std, 1e-12)
    if n_trials == 1:
        sr0 = 0.0
    else:
        q1 = norm.ppf(1.0 - 1.0 / n_trials)
        q2 = norm.ppf(1.0 - 1.0 / (n_trials * math.e))
        sr0 = sr_std * ((1.0 - EULER_GAMMA) * q1 + EULER_GAMMA * q2)
    if std <= 0:
        # 常数收益：没有可估计的分布，DSR 无定义；给 0（最保守）而非 NaN。
        return {
            "sharpe": 0.0,
            "sharpe_annual": 0.0,
            "expected_max_sharpe": round(sr0, 6),
            "deflated_sharpe": 0.0,
            "n_trials": int(n_trials),
            "samples": int(n),
        }
    series = pd.Series(arr)
    skew = float(series.skew())
    kurt = float(series.kurt() + 3.0)
    if not math.isfinite(skew):
        skew = 0.0
    if not math.isfinite(kurt):
        kurt = 3.0
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    denom = max(denom, 1e-12)
    z = (sr - sr0) * math.sqrt(max(n - 1, 1)) / math.sqrt(denom)
    return {
        "sharpe": round(sr, 6),
        "sharpe_annual": round(sr * math.sqrt(max(1, periods_per_year)), 6),
        "expected_max_sharpe": round(sr0, 6),
        "deflated_sharpe": round(float(norm.cdf(z)), 6),
        "n_trials": int(n_trials),
        "samples": int(n),
    }


def _sharpes(matrix: np.ndarray) -> np.ndarray:
    means = np.nanmean(matrix, axis=0)
    stds = np.nanstd(matrix, axis=0, ddof=1)
    out = np.zeros(matrix.shape[1], dtype=float)
    ok = stds > 0
    out[ok] = means[ok] / stds[ok]
    return out


def probability_of_backtest_overfitting(
    returns: pd.DataFrame | np.ndarray,
    *,
    n_splits: int = 16,
    max_combinations: int = 20000,
) -> dict[str, float | int]:
    """CSCV 估计 PBO。

    returns: T×N 收益矩阵（每列一个策略/参数配置）。行按时间排序。
    n_splits 必须为偶数且 >= 4；组合过多时按时间块均匀抽样。
    """
    frame = pd.DataFrame(returns).apply(pd.to_numeric, errors="coerce")
    frame = frame.dropna(how="all")
    if frame.shape[1] < 2:
        raise ValueError("PBO 至少需要 2 条策略收益序列")
    if frame.shape[0] < n_splits * 2:
        raise ValueError(f"PBO 样本不足：{frame.shape[0]} 行，需 >= {n_splits * 2}")
    if n_splits < 4 or n_splits % 2:
        raise ValueError("n_splits 必须为偶数且 >= 4")
    matrix = frame.to_numpy(dtype=float)
    blocks = np.array_split(np.arange(matrix.shape[0]), n_splits)
    all_combos = list(combinations(range(n_splits), n_splits // 2))
    if len(all_combos) > max_combinations:
        rng = np.random.default_rng(42)
        picked = rng.choice(len(all_combos), size=max_combinations, replace=False)
        all_combos = [all_combos[int(i)] for i in np.sort(picked)]

    overfit = 0
    ranks: list[float] = []
    for combo in all_combos:
        is_idx = np.concatenate([blocks[i] for i in combo])
        oos_idx = np.concatenate([blocks[i] for i in range(n_splits) if i not in combo])
        is_sr = _sharpes(matrix[is_idx])
        oos_sr = _sharpes(matrix[oos_idx])
        if not np.isfinite(is_sr).any() or not np.isfinite(oos_sr).any():
            continue
        best = int(np.nanargmax(is_sr))
        # 最优 IS 策略在 OOS 的分位（0=最差，1=最好）
        order = np.argsort(oos_sr, kind="stable")
        rank = int(np.where(order == best)[0][0]) / max(len(order) - 1, 1)
        ranks.append(rank)
        if rank < 0.5:
            overfit += 1
    if not ranks:
        raise ValueError("没有可用的 PBO 组合")
    return {
        "pbo": round(overfit / len(ranks), 4),
        "combinations": len(ranks),
        "n_splits": int(n_splits),
        "n_trials": int(frame.shape[1]),
        "samples": int(frame.shape[0]),
        "median_oos_rank": round(float(np.median(ranks)), 4),
    }
