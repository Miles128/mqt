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

# 截面频率 → 每年期数（年化/夏普换算用；勿再硬编码 12）
PERIODS_PER_YEAR = {"D": 252, "W": 52, "M": 12}


def periods_per_year(freq: str) -> int:
    """频率 → 年化期数（未知频率按月频处理）。"""
    return PERIODS_PER_YEAR.get(freq, 12)


# 频率 → 默认预测/持有跨度（交易日）。须与截面间距一致，否则相邻期前向收益
# 重叠、复利曲线不可交易（回撤/年化会被扭曲）。
DEFAULT_HORIZON = {"D": 1, "W": 5, "M": 20}


def default_horizon(freq: str) -> int:
    """频率 → 对齐的默认 horizon（交易日）。"""
    return DEFAULT_HORIZON.get(freq, 20)


def is_horizon_aligned(horizon: int, freq: str) -> bool:
    """horizon 是否与截面间距一致（不一致则复利含重叠收益）。"""
    return int(horizon) == default_horizon(freq)


# 频率 → 每个月约含多少个截面期（用于把"持有 N 个月"换算成期数）
PERIODS_PER_MONTH = {"M": 1.0, "W": 4.0, "D": 21.0}


def hold_periods(hold_months: int, freq: str) -> int:
    """持有 N 个月 → 该频率下的截面期数（≥1）。

    factor_timing 的调仓节奏以"期数"计，跨频率必须换算，否则"持有 3 个月"
    在月频=3 个月、在日频=3 天，经济含义完全不同。
    """
    per_month = PERIODS_PER_MONTH.get(freq, 1.0)
    return max(1, int(round(int(hold_months) * per_month)))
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


def to_monthly_grid(dates: list, rets: list[float]) -> list[float]:
    """把任意频率的逐期收益按自然月复利 → 月度收益序列。

    用途：跨频率对比必须回到共同网格。不同 freq 的期长不同（D=1/W=5/M=20 日），
    在其原生网格上年化会把期长差异误算成收益差异（实测月频基准累计比日频
    高一倍，纯属口径伪影）。按月复利后，年化/基准/夏普在同一尺度上可比。
    """
    import pandas as pd

    if not dates or len(dates) != len(rets):
        return []
    frame = pd.DataFrame({"date": pd.to_datetime(list(dates)), "ret": list(rets)})
    frame["month"] = frame["date"].dt.to_period("M")
    out: list[float] = []
    for _month, group in frame.groupby("month", sort=True):
        prod = 1.0
        for r in group["ret"].to_numpy(dtype=float):
            prod *= 1.0 + float(r)
        out.append(prod - 1.0)
    return out


def monthly_grid_metrics(rows: list[dict], *, key: str = "combo", bench_key: str = "benchmark") -> dict:
    """逐期明细 → 月度网格指标（年化按 ppy=12，跨频率可比）。

    rows：回测 monthly 明细（含 date 与收益列）。
    """
    from mqt.research.factor_combo import _metrics

    dates = [r.get("date") for r in rows]
    combo = [float(r.get(key, 0.0)) for r in rows]
    bench = [float(r.get(bench_key, 0.0)) for r in rows]
    combo_m = to_monthly_grid(dates, combo)
    bench_m = to_monthly_grid(dates, bench)
    if len(combo_m) < 2:
        return {}
    has_index = any(r.get("index") is not None for r in rows)
    index_m = None
    complete_index = all(r.get("index") is not None and np.isfinite(float(r["index"])) for r in rows)
    if complete_index:
        index_m = to_monthly_grid(dates, [float(r["index"]) for r in rows])
    metrics = _metrics(combo_m, bench_m, index_m, periods_per_year=12)
    if has_index and not complete_index:
        metrics.update({"index_annual": None, "excess_vs_index": None,
                        "index_coverage": sum(r.get("index") is not None for r in rows) / len(rows)})
    metrics["grid_months"] = len(combo_m)
    return metrics


def normalise_icir(scores: dict[str, float]) -> dict[str, float]:
    """ICIR 字典 → 归一化权重（Σ|w| = 1；全 0 时返回均权）。"""
    total = float(sum(abs(v) for v in scores.values()))
    if total <= 0:
        return {k: 1.0 / len(scores) for k in scores} if scores else {}
    return {k: v / total for k, v in scores.items()}
