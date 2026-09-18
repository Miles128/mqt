"""研究内核：截面 IC / ICIR / 权重计算的**唯一实现**。

收敛前的重复：
- 截面 Spearman IC 有 4 份实现（ic_report、factor_timing、factor_refine ×2）
- 权重有 2 份（factor_combo.combo_weights、factor_timing._rolling_weights）

各策略（组合/择时/regime/精炼）只做编排与展示，数值口径统一在本模块。
一致性由 tests/research/test_kernel_consistency.py 锁定。

术语：
- 截面 IC：某截面日内，因子值与未来收益在**股票之间**的 Spearman 秩相关；
- ICIR：IC 序列的 均值 / 标准差（含符号；负值即反向因子）；
- 权重：ICIR 归一化（除以 Σ|ICIR|），负 ICIR 自动得到反向权重。

（注：factor_analysis 的滚动 IC 是**单标的时序**相关，属不同域，不并入本内核。）
"""

from __future__ import annotations

import numpy as np
import pandas as pd

MIN_STOCKS_PER_CROSS = 50
MIN_IC_PERIODS = 4


def spearman_from_arrays(xv: np.ndarray, yv: np.ndarray) -> float:
    """已 rank 的两数组 → Spearman 秩相关（退化时返回 NaN）。"""
    xm = xv - xv.mean()
    ym = yv - yv.mean()
    denom = float(np.sqrt((xm * xm).sum() * (ym * ym).sum()))
    return float((xm * ym).sum() / denom) if denom > 0 else float("nan")


def cross_sectional_ic(
    panel: pd.DataFrame,
    factor_keys: list[str],
    *,
    min_stocks: int = MIN_STOCKS_PER_CROSS,
) -> pd.DataFrame:
    """唯一截面 IC 原语 → date × factor 的 Spearman IC 矩阵。

    规则（与历史实现完全一致，勿轻改）：
    - 截面股票数 < min_stocks：跳过该日；
    - 单因子有效样本 < min_stocks：该因子该日记 NaN；
    - 退化（某侧方差为 0）：记 NaN。
    """
    if "fwd_ret" not in panel.columns or "date" not in panel.columns:
        raise ValueError("面板缺少 date/fwd_ret 列")
    missing = [k for k in factor_keys if k not in panel.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")
    wide = panel[["date", "fwd_ret", *factor_keys]]
    rows: dict[object, dict[str, float]] = {}
    for day, group in wide.groupby("date", sort=True):
        if len(group) < min_stocks:
            continue
        fwd_rank = group["fwd_ret"].rank()
        out: dict[str, float] = {}
        for key in factor_keys:
            x = group[key].rank()
            mask = x.notna() & fwd_rank.notna()
            if mask.sum() < min_stocks:
                continue
            value = spearman_from_arrays(
                x[mask].to_numpy(dtype=float), fwd_rank[mask].to_numpy(dtype=float)
            )
            if value == value:  # not NaN
                out[key] = value
        rows[day] = out
    return pd.DataFrame.from_dict(rows, orient="index").sort_index()


def icir(mean_ic: float, std_ic: float) -> float:
    """ICIR = 均值/标准差（std<=0 → 0.0）。"""
    return float(mean_ic / std_ic) if std_ic > 0 else 0.0


def ic_stats(ic: pd.DataFrame, *, min_periods: int = MIN_IC_PERIODS) -> dict[str, dict[str, float]]:
    """IC 矩阵 → 每因子统计（mean/ic_ir/positive_ratio/samples）。

    与历史实现一致：有效期数 < min_periods 的因子直接剔除。
    """
    out: dict[str, dict[str, float]] = {}
    for key in ic.columns:
        col = ic[key].dropna()
        if len(col) < min_periods:
            continue
        ics = col.to_numpy(dtype=float)
        mean_ic = float(ics.mean())
        out[str(key)] = {
            "ic_mean": mean_ic,
            "std_ic": float(ics.std(ddof=1)),
            "ic_ir": icir(mean_ic, float(ics.std(ddof=1))),
            "ic_positive_ratio": float((ics > 0).mean()),
            "samples": int(len(ics)),
        }
    return out


def normalise_icir(scores: dict[str, float]) -> dict[str, float]:
    """ICIR 字典 → 归一化权重（Σ|w| = 1；全 0 时返回均权）。"""
    total = float(sum(abs(v) for v in scores.values()))
    if total <= 0:
        return {k: 1.0 / len(scores) for k in scores} if scores else {}
    return {k: v / total for k, v in scores.items()}
