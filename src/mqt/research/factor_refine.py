"""因子精炼：相关性聚类去重 + 假因子噪声校准。

对抗过拟合的两道防线：
1. 相关性去重：因子间截面 IC 序列相关 > 0.7 聚为一簇，每簇只保留 |ICIR|
   最高的代表，控制独立信息源数量（10-20 个）；
2. 假因子校准：生成与真因子同数量的随机因子跑同一 IC 流程，用噪声 IC
   分布的 95 分位作动态筛选阈值，替代拍脑袋的 |IC|≥0.02。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.expressions.engine import FactorDef
from mqt.research.cross_section import cross_sectional_ic_report

_MIN_STOCKS_PER_CROSS = 50


def factor_ic_series(
    panel: pd.DataFrame, factor_keys: list[str]
) -> dict[str, np.ndarray]:
    """每因子的截面 IC 序列（日期对齐为 dict key → ndarray，与 IC 报告同口径）。"""
    series: dict[str, list[float]] = {k: [] for k in factor_keys}
    dates: list[object] = []
    for day, group in panel.groupby("date", sort=True):
        if len(group) < _MIN_STOCKS_PER_CROSS:
            continue
        fwd_rank = group["fwd_ret"].rank()
        for key in factor_keys:
            if key not in group.columns:
                continue
            x = group[key].rank()
            mask = x.notna() & fwd_rank.notna()
            if mask.sum() < _MIN_STOCKS_PER_CROSS:
                continue
            xv = x[mask].to_numpy(dtype=float)
            yv = fwd_rank[mask].to_numpy(dtype=float)
            xm = xv - xv.mean()
            ym = yv - yv.mean()
            denom = float(np.sqrt((xm * xm).sum() * (ym * ym).sum()))
            if denom > 0:
                series[key].append(float((xm * ym).sum() / denom))
        dates.append(day)
    out: dict[str, np.ndarray] = {}
    for key, values in series.items():
        arr = np.array(values)
        if len(arr) >= 2:
            out[key] = arr
    return out


def cluster_factors(
    panel: pd.DataFrame,
    factor_keys: list[str],
    *,
    corr_threshold: float = 0.7,
) -> list[dict[str, object]]:
    """IC 序列相关性聚类去重：每簇保留 |ICIR| 最高代表。

    贪心：按 |ICIR| 降序，与已选代表相关 > corr_threshold 的因子并入该簇；
    否则开新簇。返回代表因子列表（附带簇成员与簇内相关均值）。
    """
    series = factor_ic_series(panel, factor_keys)
    keys = [k for k in factor_keys if k in series]
    if not keys:
        return []

    icir = {k: float(series[k].mean() / series[k].std(ddof=1)) if series[k].std(ddof=1) > 0 else 0.0 for k in keys}
    order = sorted(keys, key=lambda k: abs(icir[k]), reverse=True)

    clusters: list[dict[str, object]] = []
    rep_series: dict[str, np.ndarray] = {}
    for key in order:
        corr_max = 0.0
        rep = None
        for rkey, rseries in rep_series.items():
            if len(series[key]) == len(rseries):
                c = float(np.corrcoef(series[key], rseries)[0, 1])
                if c == c and abs(c) > corr_max:
                    corr_max, rep = abs(c), rkey
        if rep is not None and corr_max > corr_threshold:
            cluster = next(c for c in clusters if c["factor"] == rep)
            members = list(cluster["members"])
            members.append(key)
            cluster["members"] = members
        else:
            clusters.append({"factor": key, "members": [key], "icir": round(icir[key], 4)})
            rep_series[key] = series[key]

    clusters.sort(key=lambda c: abs(c["icir"]), reverse=True)
    return clusters


def noise_ic_distribution(
    panel: pd.DataFrame,
    *,
    n_factors: int = 60,
    seed: int = 42,
) -> np.ndarray:
    """假因子校准：n 个随机因子（均匀分布，与真因子同口径）的截面 IC 序列。

    返回所有假因子 IC 值拼接的数组（每期每因子一个 IC）。
    """
    rng = np.random.default_rng(seed)
    wide = panel.copy()
    if "fwd_ret" not in wide.columns:
        raise ValueError("面板缺少 fwd_ret 列")
    values: list[float] = []
    for day, group in wide.groupby("date", sort=True):
        if len(group) < _MIN_STOCKS_PER_CROSS:
            continue
        fwd_rank = group["fwd_ret"].rank()
        n = len(group)
        for _ in range(n_factors):
            noise = pd.Series(rng.random(n), index=group.index)
            x = noise.rank()
            mask = fwd_rank.notna()
            xv = x[mask].to_numpy(dtype=float)
            yv = fwd_rank[mask].to_numpy(dtype=float)
            xm = xv - xv.mean()
            ym = yv - yv.mean()
            denom = float(np.sqrt((xm * xm).sum() * (ym * ym).sum()))
            if denom > 0:
                values.append(float((xm * ym).sum() / denom))
    return np.array(values)


def calibrated_threshold(noise_ics: np.ndarray, quantile: float = 0.95) -> float:
    """噪声 IC 分布的 quantile 分位 → 动态筛选阈值（|IC| 需超过该值才有效）。"""
    if len(noise_ics) == 0:
        return 0.02
    return float(np.quantile(np.abs(noise_ics), quantile))


def refine_factors(
    panel: pd.DataFrame,
    factors: list[FactorDef],
    *,
    min_abs_ic: float = 0.02,
    corr_threshold: float = 0.7,
    noise_n: int = 60,
    noise_seed: int = 42,
) -> dict[str, object]:
    """完整精炼流程：IC 报告 → 噪声校准阈值 → 阈值筛选 → 相关性去重。

    返回：
    - calibrated_threshold：假因子校准后的动态阈值
    - passed：通过噪声阈值的因子（report 行）
    - clusters：去重后的代表因子（含簇成员）
    - noise_ic_quantiles：噪声 IC 分布分位数（参考）
    """
    report = cross_sectional_ic_report(panel, factors, min_abs_ic=0.0)
    noise = noise_ic_distribution(panel, n_factors=noise_n, seed=noise_seed)
    threshold = calibrated_threshold(noise)
    effective = max(threshold, min_abs_ic)

    passed = [r for r in report if abs(r["ic_mean"]) >= effective]
    clusters = cluster_factors(panel, [r["factor"] for r in passed], corr_threshold=corr_threshold)

    return {
        "calibrated_threshold": round(effective, 4),
        "raw_noise_threshold": round(threshold, 4),
        "noise_ic_quantiles": {
            "50%": round(float(np.quantile(np.abs(noise), 0.5)), 4),
            "90%": round(float(np.quantile(np.abs(noise), 0.9)), 4),
            "95%": round(float(np.quantile(np.abs(noise), 0.95)), 4),
            "99%": round(float(np.quantile(np.abs(noise), 0.99)), 4),
        },
        "passed_count": len(passed),
        "independent_count": len(clusters),
        "passed": passed,
        "clusters": clusters,
    }
