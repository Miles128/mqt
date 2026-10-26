"""市场状态切换组合：regime 判定 + 因子集月度轮动。

牛市（沪深300 收盘 > 200 日均线）用进攻因子（动量/趋势），
震荡/熊市用防御因子（低波动/流动性/反转）——对症低波动因子的
牛市逆风问题（长样本验证：样本外 −7.9% 主要发生在牛市段）。

三状态化（regime_labels3 / regime_combo3）：牛/震荡/熊三态 +
滞后确认，降低 MA200 穿越期的频繁误切换（实测 2026-07 曾 6 次
穿越 MA200——震荡期集合级硬切最易打脸）。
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
from mqt.research.factor_combo import _index_ret, _metrics, _monthly_score, score_breakdown
from mqt.research.validation import deflated_sharpe_ratio


def regime_labels(bench_bars: pd.DataFrame, ma_window: int = 200) -> pd.Series:
    """沪深300 日线 → 每日 regime（1=牛市：收盘 > MA；0=震荡/熊市）。

    bench_bars：含 date/close 的 DataFrame；返回 index=datetime 的 0/1 Series。
    """
    df = bench_bars.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    ma = df["close"].rolling(ma_window).mean()
    return (df["close"] > ma).astype(int).rename("regime")


def regime_labels3(
    bench_bars: pd.DataFrame,
    ma_window: int = 200,
    band_pct: float = 0.02,
    confirm_days: int = 3,
) -> pd.Series:
    """三态 regime：bull / chop / bear，含滞后确认。

    - bull：收盘 > MA×(1+band) 且连续 confirm_days 日维持；
    - bear：收盘 < MA×(1-band) 且连续 confirm_days 日维持；
    - 否则 chop（MA 附近震荡带）。
    状态切换需连续 confirm_days 日确认才生效——过滤 MA 穿越噪声。
    """
    df = bench_bars.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    ma = df["close"].rolling(ma_window).mean()
    raw = pd.Series("chop", index=df.index, dtype=object)
    above = df["close"] > ma * (1 + band_pct)
    below = df["close"] < ma * (1 - band_pct)
    raw[above] = "bull"
    raw[below] = "bear"

    # 滞后确认：状态只有连续 confirm_days 日一致才切换
    confirmed = raw.copy()
    run = 0
    prev = None
    for i, (idx, val) in enumerate(raw.items()):
        if val == prev:
            run += 1
        else:
            run = 1
            prev = val
        if run < confirm_days:
            confirmed.iloc[i] = confirmed.iloc[max(0, i - 1)] if i > 0 else "chop"
    return confirmed.rename("regime")


def regime_combo(
    panel: pd.DataFrame,
    *,
    bull_keys: list[str],
    bear_keys: list[str],
    bull_weights: dict[str, float],
    bear_weights: dict[str, float],
    regime: pd.Series,
    top_k: int = 20,
    fee: float = 0.0003,
    slippage: float = 0.0,
    stamp: float = STAMP_DUTY_A,
    periods_per_year: int = 12,
    account_size: float = 0.0,
    impact_k: float = IMPACT_K,
    max_adv_pct: float = 0.0,
    index_fwd: dict | None = None,
) -> dict[str, object]:
    """双因子集 regime 轮动组合：每月按该日 regime 选权重集打分调仓。

    regime：index 为调仓日（截面日）的 0/1 Series；截面日不在 regime
    中的期跳过（基准数据缺失）。

    权重由调用方定标：train_frac 生效时须用切分点之前的区段（样本外），
    见简报 11.8 / issue #36。
    """
    wide = panel.copy()
    if "fwd_ret" not in wide.columns or "date" not in wide.columns or "symbol" not in wide.columns:
        raise ValueError("面板缺少 date/symbol/fwd_ret 列")
    all_keys = sorted(set(bull_keys) | set(bear_keys))
    missing = [k for k in all_keys if k not in wide.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")

    dates = sorted(wide["date"].unique())
    prev_held: set[str] = set()
    monthly_rows: list[dict[str, object]] = []
    last_context: tuple[pd.DataFrame, list[str], dict[str, float], list[str]] | None = None
    combo_rets: list[float] = []
    bench_rets: list[float] = []
    index_rets: list[float] = []
    turnover_total = 0.0
    regime_counts = {"bull": 0, "bear": 0}
    skipped = 0

    for day in dates:
        regime_val = regime.get(day)
        if regime_val is None:
            skipped += 1
            continue
        is_bull = bool(int(regime_val))
        weights = bull_weights if is_bull else bear_weights
        factor_keys = bull_keys if is_bull else bear_keys
        group = wide[wide["date"] == day]
        if len(group) < top_k:
            skipped += 1
            continue
        score = _monthly_score(group, factor_keys, weights)
        section = group  # 完整截面（算法分明细的分位口径）
        group = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
        group = capacity_limit(
            group, account_size=account_size, top_k=top_k, max_adv_pct=max_adv_pct
        )
        if len(group) < top_k:
            skipped += 1
            continue
        picked = group.sort_values("score", ascending=False).head(top_k)
        bench = float(wide[wide["date"] == day]["fwd_ret"].mean())
        held = set(picked["symbol"].tolist())
        overlap = len(prev_held & held)
        turnover = 1.0 - overlap / max(len(prev_held), 1) if prev_held else 1.0
        prev_held = held
        turnover_total += turnover
        combo = float(picked["fwd_ret"].mean())
        impact = section_impact(picked, account_size=account_size, top_k=top_k, k=impact_k)
        cost = turnover_cost(turnover, fee, slippage, stamp, impact)
        combo_rets.append(combo - cost)
        bench_rets.append(bench)
        idx_ret = _index_ret(index_fwd, day)
        if index_fwd is not None:
            index_rets.append(idx_ret if idx_ret is not None else float("nan"))
        regime_counts["bull" if is_bull else "bear"] += 1
        monthly_rows.append(
            {
                "date": str(day)[:10],
                "regime": "bull" if is_bull else "bear",
                "combo": round(combo - cost, 6),
                "benchmark": round(bench, 6),
                "index": round(idx_ret, 6) if idx_ret is not None else None,
                "turnover": round(turnover, 4),
                "cost": round(cost, 6),
                "top": [str(s) for s in picked["symbol"].head(10)],
            }
        )
        last_context = (section, factor_keys, weights, [str(s) for s in picked["symbol"].head(10)])

    if not combo_rets:
        raise ValueError("无可回测期：regime 数据与截面日期无重叠")
    if last_context is not None and monthly_rows:
        # 最新一期选股的算法分明细（逐因子贡献之和 = 算法分，供界面展示怎么算）
        grp, keys, wts, syms = last_context
        monthly_rows[-1]["detail"] = score_breakdown(grp, keys, wts, syms)
    equity = np.cumprod([1.0 + r for r in combo_rets])
    bench_equity = np.cumprod([1.0 + r for r in bench_rets])
    metrics = _metrics(combo_rets, bench_rets, index_rets if index_fwd is not None else None, periods_per_year=periods_per_year)
    metrics["avg_turnover"] = round(turnover_total / len(combo_rets), 4)
    result = {
        "months": len(combo_rets),
        "skipped_months": skipped,
        "regime_counts": regime_counts,
        "cost_model": cost_model(account_size, impact_k, stamp),
        "capacity_model": {"max_adv_pct": float(max_adv_pct)},
        "metrics": metrics,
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
        result["validation"] = deflated_sharpe_ratio(
            combo_rets,
            n_trials=max(1, len(all_keys)),
            periods_per_year=periods_per_year,
        )
    return result


def regime_combo3(
    panel: pd.DataFrame,
    *,
    bull_keys: list[str],
    chop_keys: list[str],
    bear_keys: list[str],
    bull_weights: dict[str, float],
    chop_weights: dict[str, float],
    bear_weights: dict[str, float],
    regime: pd.Series,
    top_k: int = 20,
    fee: float = 0.0003,
    slippage: float = 0.0,
    stamp: float = STAMP_DUTY_A,
    periods_per_year: int = 12,
    account_size: float = 0.0,
    impact_k: float = IMPACT_K,
    max_adv_pct: float = 0.0,
    index_fwd: dict | None = None,
) -> dict[str, object]:
    """三态 regime 轮动组合：bull/chop/bear 各用一套因子集。

    与 regime_combo 同构，仅把 0/1 扩展为三态（regime 值取 bull/chop/bear
    字符串）。chop 态用中性权重集（低波动+流动性+价值），轻仓防御。
    """
    wide = panel.copy()
    if "fwd_ret" not in wide.columns or "date" not in wide.columns or "symbol" not in wide.columns:
        raise ValueError("面板缺少 date/symbol/fwd_ret 列")
    all_keys = sorted(set(bull_keys) | set(chop_keys) | set(bear_keys))
    missing = [k for k in all_keys if k not in wide.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")

    states = {"bull": (bull_keys, bull_weights), "chop": (chop_keys, chop_weights), "bear": (bear_keys, bear_weights)}
    dates = sorted(wide["date"].unique())
    prev_held: set[str] = set()
    monthly_rows: list[dict[str, object]] = []
    last_context: tuple[pd.DataFrame, list[str], dict[str, float], list[str]] | None = None
    combo_rets: list[float] = []
    bench_rets: list[float] = []
    index_rets: list[float] = []
    turnover_total = 0.0
    regime_counts = {"bull": 0, "chop": 0, "bear": 0}
    skipped = 0

    for day in dates:
        regime_val = regime.get(day)
        if regime_val is None or regime_val not in states:
            skipped += 1
            continue
        factor_keys, weights = states[regime_val]
        group = wide[wide["date"] == day]
        if len(group) < top_k:
            skipped += 1
            continue
        score = _monthly_score(group, factor_keys, weights)
        section = group  # 完整截面（算法分明细的分位口径）
        group = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
        group = capacity_limit(
            group, account_size=account_size, top_k=top_k, max_adv_pct=max_adv_pct
        )
        if len(group) < top_k:
            skipped += 1
            continue
        picked = group.sort_values("score", ascending=False).head(top_k)
        bench = float(wide[wide["date"] == day]["fwd_ret"].mean())
        held = set(picked["symbol"].tolist())
        overlap = len(prev_held & held)
        turnover = 1.0 - overlap / max(len(prev_held), 1) if prev_held else 1.0
        prev_held = held
        turnover_total += turnover
        combo = float(picked["fwd_ret"].mean())
        impact = section_impact(picked, account_size=account_size, top_k=top_k, k=impact_k)
        cost = turnover_cost(turnover, fee, slippage, stamp, impact)
        combo_rets.append(combo - cost)
        bench_rets.append(bench)
        idx_ret = _index_ret(index_fwd, day)
        if index_fwd is not None:
            index_rets.append(idx_ret if idx_ret is not None else float("nan"))
        regime_counts[regime_val] += 1
        monthly_rows.append(
            {
                "date": str(day)[:10],
                "regime": regime_val,
                "combo": round(combo - cost, 6),
                "benchmark": round(bench, 6),
                "index": round(idx_ret, 6) if idx_ret is not None else None,
                "turnover": round(turnover, 4),
                "cost": round(cost, 6),
                "top": [str(s) for s in picked["symbol"].head(10)],
            }
        )
        last_context = (section, factor_keys, weights, [str(s) for s in picked["symbol"].head(10)])

    if not combo_rets:
        raise ValueError("无可回测期：regime 数据与截面日期无重叠")
    if last_context is not None and monthly_rows:
        # 最新一期选股的算法分明细（逐因子贡献之和 = 算法分，供界面展示怎么算）
        grp, keys, wts, syms = last_context
        monthly_rows[-1]["detail"] = score_breakdown(grp, keys, wts, syms)
    equity = np.cumprod([1.0 + r for r in combo_rets])
    bench_equity = np.cumprod([1.0 + r for r in bench_rets])
    metrics = _metrics(combo_rets, bench_rets, index_rets if index_fwd is not None else None, periods_per_year=periods_per_year)
    metrics["avg_turnover"] = round(turnover_total / len(combo_rets), 4)
    result = {
        "months": len(combo_rets),
        "skipped_months": skipped,
        "regime_counts": regime_counts,
        "cost_model": cost_model(account_size, impact_k, stamp),
        "capacity_model": {"max_adv_pct": float(max_adv_pct)},
        "metrics": metrics,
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
        result["validation"] = deflated_sharpe_ratio(
            combo_rets,
            n_trials=max(1, len(all_keys)),
            periods_per_year=periods_per_year,
        )
    return result
