"""因子级择时组合：每因子按滚动 IC 证据独立启用/加权，替代 regime 硬切换。

背景：regime 双因子集（集合级硬切）样本外 −1.2% 已是最优，但"四信号统一"
（把 pb/lhb 塞进两套权重集）样本外 −3.2%——集合级硬切在验证段（全牛市）
稀释了动量权重。因子级择时的思路：不预先分组，每月用过去 W 期滚动 IC
决定每个因子的启用与权重符号——信号"能用就用、失效自动归零"。

无前瞻：t 月权重只用 t-W..t-1 月的截面 IC，从不使用当期/t+ 数据。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.factor_combo import _metrics, _monthly_score

_MIN_STOCKS_PER_CROSS = 50


def ic_matrix(panel: pd.DataFrame, factor_keys: list[str]) -> pd.DataFrame:
    """面板 → 每截面日的因子 Spearman IC 矩阵（index=date，columns=factor_keys）。

    与 cross_sectional_ic_report 相同的向量化 spearman，但保留逐期序列
    供滚动窗口使用（每期因子需 ≥50 只有效股票，否则该期置 NaN）。
    """
    if "fwd_ret" not in panel.columns or "date" not in panel.columns:
        raise ValueError("面板缺少 date/fwd_ret 列")
    missing = [k for k in factor_keys if k not in panel.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")
    wide = panel[["date", "fwd_ret", *factor_keys]].copy()
    rows: dict[pd.Timestamp, dict[str, float]] = {}
    for day, group in wide.groupby("date", sort=True):
        if len(group) < _MIN_STOCKS_PER_CROSS:
            continue
        fwd_rank = group["fwd_ret"].rank()
        out: dict[str, float] = {}
        for key in factor_keys:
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
                out[key] = float((xm * ym).sum() / denom)
        rows[day] = out
    return pd.DataFrame.from_dict(rows, orient="index").sort_index()


def _rolling_weights(
    ic: pd.DataFrame, window: int, min_abs_ic: float
) -> list[dict[str, float]]:
    """滚动窗口 IC → 每期因子权重（|滚动 IC| 达标才启用，权重=ICIR/Σ|ICIR|）。"""
    periods: list[dict[str, float]] = []
    for i in range(window, len(ic)):
        win = ic.iloc[i - window : i]
        weights: dict[str, float] = {}
        for key in ic.columns:
            valid = win[key].dropna()
            if len(valid) < max(4, window // 3):
                continue
            mean_ic = float(valid.mean())
            std_ic = float(valid.std(ddof=1))
            if abs(mean_ic) < min_abs_ic or std_ic <= 0:
                continue
            weights[key] = mean_ic / std_ic
        total = float(sum(abs(v) for v in weights.values()))
        if total > 0:
            weights = {k: v / total for k, v in weights.items()}
        periods.append(weights)
    return periods


def factor_timing(
    panel: pd.DataFrame,
    factor_keys: list[str],
    *,
    window: int = 12,
    min_abs_ic: float = 0.03,
    top_k: int = 30,
    fee: float = 0.0003,
    slippage: float = 0.0,
    train_frac: float | None = None,
) -> dict[str, object]:
    """滚动 IC 因子级择时组合回测。

    window：滚动 IC 窗口（月）；min_abs_ic：启用阈值（噪声 95 分位 ≈ 0.037）。
    train_frac（可选）：样本外验证模式——仅回测后 (1-train_frac) 段，
    滚动窗口允许回溯至训练段（无前瞻），结构对齐 run_combo 便于对比。
    """
    wide = panel.copy()
    if "fwd_ret" not in wide.columns or "date" not in wide.columns or "symbol" not in wide.columns:
        raise ValueError("面板缺少 date/symbol/fwd_ret 列")
    missing = [k for k in factor_keys if k not in wide.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")

    ic = ic_matrix(wide, factor_keys)
    periods = _rolling_weights(ic, window, min_abs_ic)
    # 只回测有效截面（≥50 只股票的日期，与 ic_matrix 对齐），跳过稀疏伪截面
    dates = sorted(ic.index)
    if len(periods) != len(dates) - window:
        raise ValueError("滚动窗口与截面日期数不一致")
    dates = dates[window:]

    if train_frac is not None:
        n_train = int(len(dates) * train_frac)
        dates = dates[n_train:]
        periods = periods[n_train:]

    prev_held: set[str] = set()
    monthly_rows: list[dict[str, object]] = []
    combo_rets: list[float] = []
    bench_rets: list[float] = []
    turnover_total = 0.0
    inactive_months = 0

    for day, weights in zip(dates, periods, strict=False):
        group = wide[wide["date"] == day]
        if len(group) < top_k:
            continue
        bench = float(group["fwd_ret"].mean()) if group["fwd_ret"].notna().any() else np.nan
        active_keys = list(weights.keys())
        if not active_keys:
            # 当期无信号：持有基准（不换仓、不计成本）——中性立场
            inactive_months += 1
            monthly_rows.append(
                {
                    "date": str(day)[:10],
                    "combo": round(bench, 6),
                    "benchmark": round(bench, 6),
                    "turnover": 0.0,
                    "active_factors": [],
                    "top": [],
                }
            )
            combo_rets.append(bench)
            bench_rets.append(bench)
            continue
        score = _monthly_score(group, active_keys, weights)
        group = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
        if len(group) < top_k:
            continue
        picked = group.sort_values("score", ascending=False).head(top_k)
        held = set(picked["symbol"].tolist())
        overlap = len(prev_held & held)
        turnover = 1.0 - overlap / max(len(prev_held), 1) if prev_held else 1.0
        prev_held = held
        turnover_total += turnover
        combo = float(picked["fwd_ret"].mean())
        cost = turnover * 2 * (fee + slippage)
        combo_rets.append(combo - cost)
        bench_rets.append(bench)
        monthly_rows.append(
            {
                "date": str(day)[:10],
                "combo": round(combo - cost, 6),
                "benchmark": round(bench, 6),
                "turnover": round(turnover, 4),
                "active_factors": active_keys,
                "top": [str(s) for s in picked["symbol"].head(10)],
            }
        )

    if not combo_rets:
        raise ValueError("无可回测期：截面不足或窗口覆盖全部日期")
    equity = np.cumprod([1.0 + r for r in combo_rets])
    bench_equity = np.cumprod([1.0 + r for r in bench_rets])
    metrics = _metrics(combo_rets, bench_rets)
    metrics["avg_turnover"] = round(turnover_total / len(combo_rets), 4)

    usage: dict[str, int] = {}
    for row in monthly_rows:
        for k in row["active_factors"]:
            usage[k] = usage.get(k, 0) + 1
    out = {
        "months": len(combo_rets),
        "inactive_months": inactive_months,
        "metrics": metrics,
        "factor_usage": {k: round(v / max(len(monthly_rows), 1), 4) for k, v in usage.items()},
        "equity": [
            {"time": m["date"], "value": round(float(v), 4)}
            for m, v in zip(monthly_rows, equity, strict=False)
        ],
        "benchmark_equity": [
            {"time": m["date"], "value": round(float(v), 4)}
            for m, v in zip(monthly_rows, bench_equity, strict=False)
        ],
        "monthly": monthly_rows,
    }
    if train_frac is not None:
        return {
            "out_of_sample": out,
            "train_months": int(len(dates) * train_frac),
        }
    return out