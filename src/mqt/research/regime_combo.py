"""市场状态切换组合：regime 判定 + 双因子集月度轮动。

牛市（沪深300 收盘 > 200 日均线）用进攻因子（动量/趋势），
震荡/熊市用防御因子（低波动/流动性/反转）——对症低波动因子的
牛市逆风问题（长样本验证：样本外 −7.9% 主要发生在牛市段）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.factor_combo import _metrics, _monthly_score


def regime_labels(bench_bars: pd.DataFrame, ma_window: int = 200) -> pd.Series:
    """沪深300 日线 → 每日 regime（1=牛市：收盘 > MA；0=震荡/熊市）。

    bench_bars：含 date/close 的 DataFrame；返回 index=datetime 的 0/1 Series。
    """
    df = bench_bars.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    ma = df["close"].rolling(ma_window).mean()
    return (df["close"] > ma).astype(int).rename("regime")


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
) -> dict[str, object]:
    """双因子集 regime 轮动组合：每月按该日 regime 选权重集打分调仓。

    regime：index 为调仓日（截面日）的 0/1 Series；截面日不在 regime
    中的期跳过（基准数据缺失）。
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
    combo_rets: list[float] = []
    bench_rets: list[float] = []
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
        group = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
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
        cost = turnover * 2 * (fee + slippage)
        combo_rets.append(combo - cost)
        bench_rets.append(bench)
        regime_counts["bull" if is_bull else "bear"] += 1
        monthly_rows.append(
            {
                "date": str(day)[:10],
                "regime": "bull" if is_bull else "bear",
                "combo": round(combo - cost, 6),
                "benchmark": round(bench, 6),
                "turnover": round(turnover, 4),
                "top": [str(s) for s in picked["symbol"].head(10)],
            }
        )

    if not combo_rets:
        raise ValueError("无可回测期：regime 数据与截面日期无重叠")
    equity = np.cumprod([1.0 + r for r in combo_rets])
    bench_equity = np.cumprod([1.0 + r for r in bench_rets])
    metrics = _metrics(combo_rets, bench_rets)
    metrics["avg_turnover"] = round(turnover_total / len(combo_rets), 4)
    return {
        "months": len(combo_rets),
        "skipped_months": skipped,
        "regime_counts": regime_counts,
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
