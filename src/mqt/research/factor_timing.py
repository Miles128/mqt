"""因子级择时组合：每因子按滚动 IC 证据独立启用/加权，替代 regime 硬切换。

背景：regime 双因子集（集合级硬切）样本外 −1.2% 已是最优，但"四信号统一"
（把 pb/lhb 塞进两套权重集）样本外 −3.2%——集合级硬切在验证段（全牛市）
稀释了动量权重。因子级择时的思路：不预先分组，每月用过去 W 期滚动 IC
决定每个因子的启用与权重符号——信号"能用就用、失效自动归零"。

t 日权重仅使用标签在 t 日之前全部到期的历史截面 IC，取最近 W 个完整截面。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.costs import (
    IMPACT_K,
    STAMP_DUTY_A,
    capacity_limit,
    cost_model,
    section_impact,
    turnover_cost,
)
from mqt.research.factor_combo import (
    _apply_liquidity_floor,
    _index_ret,
    _metrics,
    _monthly_score,
    score_breakdown,
)
from mqt.research.validation import deflated_sharpe_ratio

LIVE_HOLD_MONTHS = 3
LIVE_TOP_K = 50
LIVE_HORIZON = 60


def hold_aligned_horizon(hold_months: int, explicit: int | None = None) -> int:
    """季频持有应对齐约 60 个交易日标签；调用方显式传入则尊重。"""
    if explicit is not None:
        return int(explicit)
    return 20 * max(1, int(hold_months))


def ic_matrix(panel: pd.DataFrame, factor_keys: list[str]) -> pd.DataFrame:
    """面板 → 每截面日的因子 Spearman IC 矩阵（**唯一实现见 kernels**）。"""
    from mqt.research.kernels import cross_sectional_ic

    return cross_sectional_ic(panel, factor_keys)


def _rolling_weights(
    ic: pd.DataFrame,
    window: int,
    min_abs_ic: float,
    *,
    mode: str = "ic",
    vote_ic: pd.DataFrame | None = None,
    label_ends: pd.Series | None = None,
) -> list[dict[str, float]]:
    """滚动窗口 IC → 每期因子权重（内核口径：ICIR 归一化 + 阈值过滤）。

    mode：ic=裸滚动 IC 阈值（默认，稳健）；icir=ICIR 阈值（滚动 12 期分母
    噪声大，实测弱于 ic）。vote_ic：双窗口投票（长窗口 IC 也需达标）。
    """
    from mqt.research.kernels import icir, normalise_icir

    dates = pd.DatetimeIndex(pd.to_datetime(ic.index))
    ends = (
        pd.to_datetime(label_ends.reindex(ic.index))
        if label_ends is not None
        else pd.Series(dates, index=ic.index)
    )
    periods: list[dict[str, float]] = []
    for i in range(window, len(ic)):
        eligible = np.flatnonzero((dates < dates[i]) & (ends < dates[i]).to_numpy())
        if len(eligible) < window:
            periods.append({})
            continue
        win = ic.iloc[eligible[-window:]]
        scores: dict[str, float] = {}
        for key in ic.columns:
            valid = win[key].dropna()
            if len(valid) < max(4, window // 3):
                continue
            mean_ic = float(valid.mean())
            std_ic = float(valid.std(ddof=1))
            if std_ic <= 0:
                continue
            stat = mean_ic / std_ic if mode == "icir" else mean_ic
            if abs(stat) < min_abs_ic:
                continue
            if vote_ic is not None:
                slow_win = vote_ic.iloc[eligible[-2 * window :]]
                slow_valid = slow_win[key].dropna()
                if len(slow_valid) < 4:
                    continue
                slow_mean = float(slow_valid.mean())
                if abs(slow_mean) < min_abs_ic * 0.7:
                    continue
            scores[key] = icir(mean_ic, std_ic)
        periods.append(normalise_icir(scores) if scores else {})
    return periods


def factor_timing(
    panel: pd.DataFrame,
    factor_keys: list[str],
    *,
    window: int = 12,
    min_abs_ic: float = 0.03,
    mode: str = "ic",
    vote: bool = False,
    top_k: int = 30,
    fee: float = 0.0003,
    slippage: float = 0.0,
    stamp: float = STAMP_DUTY_A,
    train_frac: float | None = None,
    hold_months: int = 1,
    neutralize: bool = True,
    risk_keys: list[str] | None = None,
    liquidity_col: str | None = "liquidity",
    liquidity_floor: float = 0.0,
    index_fwd: dict | None = None,
    periods_per_year: int = 12,
    account_size: float = 0.0,
    impact_k: float = IMPACT_K,
    max_adv_pct: float = 0.0,
) -> dict[str, object]:
    """滚动 IC 因子级择时组合回测。

    window：滚动 IC 窗口（月）；min_abs_ic：启用阈值（噪声 95 分位 ≈ 0.037）。
    mode：ic（默认）/ icir 启用判据；vote：双窗口投票（长窗口 IC 也达标才启用）。
    train_frac（可选）：样本外验证模式——仅回测后 (1-train_frac) 段，
    滚动窗口允许回溯至训练段（无前瞻），结构对齐 run_combo 便于对比。
    hold_months：持有期（月）。1=每月调仓；3=季度调仓（中间月份沿用上期持仓、不计换手）。
    account_size>0 时按开根号律扣冲击成本（用面板 vol20/liquidity 列），0 为关闭。
    """
    wide = panel.copy()
    if "fwd_ret" not in wide.columns or "date" not in wide.columns or "symbol" not in wide.columns:
        raise ValueError("面板缺少 date/symbol/fwd_ret 列")
    missing = [k for k in factor_keys if k not in wide.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")

    from mqt.research.label_timing import section_label_ends

    label_ends = section_label_ends(wide)
    ic = ic_matrix(wide, factor_keys)
    vote_ic = ic_matrix(wide, factor_keys) if vote else None
    periods = _rolling_weights(
        ic, window, min_abs_ic, mode=mode, vote_ic=vote_ic, label_ends=label_ends
    )
    # 只回测有效截面（≥50 只股票的日期，与 ic_matrix 对齐），跳过稀疏伪截面
    dates = sorted(ic.index)
    if len(periods) != len(dates) - window:
        raise ValueError("滚动窗口与截面日期数不一致")
    dates = dates[window:]

    n_train = 0
    if train_frac is not None:
        if not 0 < train_frac < 1:
            raise ValueError("train_frac 必须在 (0, 1) 内")
        n_train = int(len(dates) * train_frac)
        dates = dates[n_train:]
        periods = periods[n_train:]

    hold_months = max(1, int(hold_months))
    prev_held: set[str] = set()
    last_active: list[str] = []
    last_top: list[str] = []
    last_detail: dict[str, dict[str, object]] = {}
    monthly_rows: list[dict[str, object]] = []
    combo_rets: list[float] = []
    bench_rets: list[float] = []
    index_rets: list[float] = []
    turnover_total = 0.0
    inactive_months = 0
    months_since_rebalance = hold_months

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
                    "index": _index_ret(index_fwd, day),
                    "active_factors": [],
                    "top": [],
                }
            )
            combo_rets.append(bench)
            bench_rets.append(bench)
            if index_fwd is not None:
                idx_ret = _index_ret(index_fwd, day)
                index_rets.append(idx_ret if idx_ret is not None else float("nan"))
            continue

        do_rebalance = months_since_rebalance >= hold_months or not prev_held
        if not do_rebalance:
            held_group = group[group["symbol"].isin(prev_held)].dropna(subset=["fwd_ret"])
            if len(held_group) >= max(5, top_k // 4):
                combo = float(held_group["fwd_ret"].mean())
                monthly_rows.append(
                    {
                        "date": str(day)[:10],
                        "combo": round(combo, 6),
                        "benchmark": round(bench, 6),
                        "turnover": 0.0,
                        "index": _index_ret(index_fwd, day),
                        "active_factors": last_active,
                        "top": last_top,
                    }
                )
                combo_rets.append(combo)
                bench_rets.append(bench)
                if index_fwd is not None:
                    idx_ret = _index_ret(index_fwd, day)
                    index_rets.append(idx_ret if idx_ret is not None else float("nan"))
                months_since_rebalance += 1
                continue
            do_rebalance = True

        score = _monthly_score(
            group, active_keys, weights, neutralize=neutralize, risk_keys=risk_keys
        )
        scored = _apply_liquidity_floor(
            group.assign(score=score).dropna(subset=["score", "fwd_ret"]),
            liquidity_col,
            liquidity_floor,
        )
        scored = capacity_limit(
            scored,
            account_size=account_size,
            top_k=top_k,
            max_adv_pct=max_adv_pct,
        )
        if len(scored) < top_k:
            continue
        picked = scored.sort_values("score", ascending=False).head(top_k)
        held = set(picked["symbol"].tolist())
        overlap = len(prev_held & held)
        turnover = 1.0 - overlap / max(len(prev_held), 1) if prev_held else 1.0
        prev_held = held
        last_active = active_keys
        last_top = [str(s) for s in picked["symbol"].head(10)]
        # 本次调仓选股的算法分明细（持有月沿用），逐因子贡献之和 = 算法分
        last_detail = score_breakdown(
            group, active_keys, weights, last_top, neutralize=neutralize, risk_keys=risk_keys
        )
        months_since_rebalance = 1
        turnover_total += turnover
        combo = float(picked["fwd_ret"].mean())
        impact = section_impact(picked, account_size=account_size, top_k=top_k, k=impact_k)
        cost = turnover_cost(turnover, fee, slippage, stamp, impact)
        combo_rets.append(combo - cost)
        bench_rets.append(bench)
        idx_ret = _index_ret(index_fwd, day)
        if index_fwd is not None:
            index_rets.append(idx_ret if idx_ret is not None else float("nan"))
        monthly_rows.append(
            {
                "date": str(day)[:10],
                "combo": round(combo - cost, 6),
                "benchmark": round(bench, 6),
                "turnover": round(turnover, 4),
                "cost": round(cost, 6),
                "active_factors": active_keys,
                "top": last_top,
                **({"index": round(idx_ret, 6)} if idx_ret is not None else {}),
            }
        )

    if not combo_rets:
        raise ValueError("无可回测期：截面不足或窗口覆盖全部日期")
    if monthly_rows and monthly_rows[-1].get("top") and last_detail:
        # 最新一期持仓的算法分明细（沿用最近一次调仓口径，供界面展示怎么算）
        monthly_rows[-1]["detail"] = last_detail
    equity = np.cumprod([1.0 + r for r in combo_rets])
    bench_equity = np.cumprod([1.0 + r for r in bench_rets])
    metrics = _metrics(
        combo_rets,
        bench_rets,
        index_rets if index_fwd is not None else None,
        periods_per_year=periods_per_year,
    )
    metrics["avg_turnover"] = round(turnover_total / len(combo_rets), 4)

    usage: dict[str, int] = {}
    for row in monthly_rows:
        for k in row["active_factors"]:
            usage[k] = usage.get(k, 0) + 1
    mature_ic = ic.loc[
        (pd.to_datetime(ic.index) < pd.Timestamp(dates[-1]))
        & (pd.to_datetime(label_ends.reindex(ic.index)) < pd.Timestamp(dates[-1])).to_numpy()
    ]
    last_window_ic = {
        k: round(float(mature_ic[k].iloc[-window:].mean()), 4)
        for k in factor_keys
        if k in ic.columns and mature_ic[k].iloc[-window:].notna().any()
    }
    out = {
        "label_timing": {
            "policy": "complete_section_label_end < decision_date",
            "window": window,
            "first_decision": str(dates[0])[:10],
            "last_decision": str(dates[-1])[:10],
        },
        "months": len(combo_rets),
        "inactive_months": inactive_months,
        "hold_months": hold_months,
        "cost_model": cost_model(account_size, impact_k, stamp),
        "capacity_model": {"max_adv_pct": float(max_adv_pct)},
        "metrics": metrics,
        "factor_usage": {k: round(v / max(len(monthly_rows), 1), 4) for k, v in usage.items()},
        "last_window_ic": last_window_ic,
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
    if len(combo_rets) >= 3:
        out["validation"] = deflated_sharpe_ratio(
            combo_rets,
            n_trials=max(1, len(factor_keys)),
            periods_per_year=periods_per_year,
        )
    if train_frac is not None:
        return {
            "out_of_sample": out,
            "train_months": n_train,
            "last_window_ic": last_window_ic,
        }
    return out
