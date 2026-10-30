"""因子组合：ICIR 加权打分 + 月度调仓组合回测。

链路：面板（月末截面）→ 因子 rank 标准化 → ICIR 加权打分 →
每月选 Top K → 等权持有至下月 → 组合净值 vs 全市场等权基准。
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
from mqt.research.factor_refine import DEFAULT_RISK_KEYS, neutralize_cross_section
from mqt.research.validation import deflated_sharpe_ratio


def combo_weights(report: list[dict[str, object]]) -> dict[str, float]:
    """IC 报告 → 因子权重（ic_ir 含符号：负 ICIR 自动反向；口径见 kernels）。"""
    from mqt.research.kernels import normalise_icir

    return normalise_icir({str(r["factor"]): float(r["ic_ir"]) for r in report})


def _score_parts(
    panel: pd.DataFrame,
    factor_keys: list[str],
    weights: dict[str, float],
    *,
    neutralize: bool = True,
    risk_keys: list[str] | None = None,
) -> tuple[pd.Series, pd.DataFrame]:
    """截面 rank(pct) 标准化 → 加权打分，同时返回因子分位矩阵（均与 panel 同索引）。"""
    work = (
        neutralize_cross_section(panel, factor_keys, risk_keys or list(DEFAULT_RISK_KEYS))
        if neutralize
        else panel
    )
    ranked = work.groupby("date", sort=False)[factor_keys].rank(pct=True)
    score = pd.Series(np.nan, index=panel.index)
    for key, weight in weights.items():
        if key not in ranked.columns:
            continue
        score = score.fillna(0.0) + ranked[key].fillna(0.0) * weight
    return score, ranked


def _monthly_score(
    panel: pd.DataFrame,
    factor_keys: list[str],
    weights: dict[str, float],
    *,
    neutralize: bool = True,
    risk_keys: list[str] | None = None,
) -> pd.Series:
    """截面 rank(pct) 标准化 → 加权打分（与 panel 同索引）。"""
    score, _ = _score_parts(
        panel, factor_keys, weights, neutralize=neutralize, risk_keys=risk_keys
    )
    return score


def score_breakdown(
    panel: pd.DataFrame,
    factor_keys: list[str],
    weights: dict[str, float],
    symbols: list[str],
    *,
    neutralize: bool = True,
    risk_keys: list[str] | None = None,
) -> dict[str, dict[str, object]]:
    """选股算法分明细：每只股票的综合分与逐因子贡献（供界面展示算法分怎么算）。

    panel 须是选股当期的完整截面（分位在全截面上计算，不能只传入选股子集）。
    算法分 = Σ(因子截面百分位 × ICIR 归一化权重) × 100（百分制）；
    明细按 |贡献| 降序，contribution 与 score 同为百分制（各项之和 = score）。
    """
    if panel.empty or "symbol" not in panel.columns:
        return {}
    _, ranked = _score_parts(
        panel, factor_keys, weights, neutralize=neutralize, risk_keys=risk_keys
    )
    out: dict[str, dict[str, object]] = {}
    for sym in symbols:
        rows = panel.index[panel["symbol"] == sym]
        if len(rows) == 0:
            continue
        row = rows[0]
        items: list[dict[str, object]] = []
        for key, weight in weights.items():
            if key not in ranked.columns:
                continue
            rank = float(ranked.loc[row, key])
            if rank != rank:  # NaN → 当期无该因子值
                continue
            items.append(
                {
                    "factor": key,
                    "weight": round(float(weight), 4),
                    "rank": round(rank, 4),
                    "contribution": round(rank * float(weight) * 100, 2),
                }
            )
        items.sort(key=lambda it: abs(it["contribution"]), reverse=True)
        out[str(sym)] = {
            "score": round(sum(float(it["contribution"]) for it in items), 1),
            "factors": items,
        }
    return out


def monthly_rebalance(
    panel: pd.DataFrame,
    factor_keys: list[str],
    weights: dict[str, float],
    *,
    top_k: int = 20,
    fee: float = 0.0003,
    slippage: float = 0.0,
    stamp: float = STAMP_DUTY_A,
    neutralize: bool = True,
    risk_keys: list[str] | None = None,
    periods_per_year: int = 12,
    liquidity_col: str | None = None,
    liquidity_floor: float = 0.0,
    index_fwd: dict | None = None,
    account_size: float = 0.0,
    impact_k: float = IMPACT_K,
    max_adv_pct: float = 0.0,
    execution_constraints: bool = True,
) -> dict[str, object]:
    """月度调仓组合回测（无机器学习，纯打分排序）。

    每月末按加权打分选 Top K 等权持有；月度收益 = 所选股票 fwd_ret 均值；
    换手成本 = 未重叠比例 × 2 × (fee+slippage+单边冲击)（双边）。
    account_size>0 时按开根号律扣冲击（用面板 vol20/liquidity 列），0 为关闭。
    execution_constraints=True 且面板带 exec_buy_ok/exec_sell_ok 列时：开盘涨停
    买不进的票留现金顺延下月，跌停卖不出的旧仓保留并按实际持有计收益，换手
    成本只对实际成交部分计费。
    返回净值、基准（全市场等权）、月度明细、指标。
    """
    wide = panel.copy()
    if "fwd_ret" not in wide.columns or "date" not in wide.columns or "symbol" not in wide.columns:
        raise ValueError("面板缺少 date/symbol/fwd_ret 列")
    missing = [k for k in factor_keys if k not in wide.columns]
    if missing:
        raise ValueError(f"面板缺少因子列: {missing}")

    score = _monthly_score(
        wide, factor_keys, weights, neutralize=neutralize, risk_keys=risk_keys
    )
    wide = wide.assign(score=score)
    wide = wide.dropna(subset=["score"])
    max_per_cross = int(wide.groupby("date")["score"].count().max())
    if max_per_cross < top_k:
        raise ValueError(
            f"面板截面不足：最大一期 {max_per_cross} 只（top_k={top_k}）"
        )

    dates = sorted(wide["date"].unique())
    prev_held: set[str] = set()
    prev_blocked_sell: set[str] = set()
    monthly_rows: list[dict[str, object]] = []
    last_context: tuple[pd.DataFrame, dict[str, float], list[str]] | None = None
    combo_rets: list[float] = []
    bench_rets: list[float] = []
    index_rets: list[float] = []
    turnover_total = 0.0
    skipped = 0

    for day in dates:
        group = wide[wide["date"] == day]
        if len(group) < top_k:
            # 稀疏截面（数据未更新到月末的股票），跳过该期
            skipped += 1
            continue
        bench = float(group["fwd_ret"].mean()) if group["fwd_ret"].notna().any() else np.nan
        tradable = _apply_liquidity_floor(group, liquidity_col, liquidity_floor)
        tradable = capacity_limit(
            tradable,
            account_size=account_size,
            top_k=top_k,
            max_adv_pct=max_adv_pct,
        )
        picked = (
            tradable.sort_values("score", ascending=False)
            .dropna(subset=["fwd_ret"])
            .head(top_k)
        )
        if picked.empty or len(picked) < top_k:
            skipped += 1
            continue
        blocked_buy: list[str] = []
        blocked_sell: list[str] = []
        use_exec = execution_constraints and "exec_buy_ok" in picked.columns
        if use_exec:
            buy_ok = picked["exec_buy_ok"].fillna(False).astype(bool).to_numpy()
            blocked_buy = [str(s) for s in picked.loc[~buy_ok, "symbol"]]
            picked = picked[buy_ok]
            if len(picked) < max(3, top_k // 2):
                skipped += 1
                continue
            # 卖出侧：上期持仓中本期未入选且执行日跌停卖不出的，保留旧仓
            if prev_held:
                sell_rows = group[
                    group["symbol"].isin(prev_held - set(picked["symbol"]))
                ]
                if len(sell_rows) and "exec_sell_ok" in sell_rows.columns:
                    sell_ok = sell_rows["exec_sell_ok"].fillna(False).astype(bool)
                    blocked_sell = [str(s) for s in sell_rows.loc[~sell_ok, "symbol"]]
        held = set(picked["symbol"].tolist()) | set(blocked_sell)
        sellable_prev = prev_held - prev_blocked_sell
        overlap = len(sellable_prev & held)
        if sellable_prev:
            turnover = 1.0 - overlap / len(sellable_prev)
        else:
            turnover = 0.0 if prev_held else 1.0
        prev_held = held
        prev_blocked_sell = set(blocked_sell)
        turnover_total += turnover

        if blocked_sell:
            extra = group.loc[
                group["symbol"].isin(blocked_sell), "fwd_ret"
            ].dropna()
            combo = float(pd.concat([picked["fwd_ret"], extra]).mean())
        else:
            combo = float(picked["fwd_ret"].mean())
        impact = section_impact(picked, account_size=account_size, top_k=top_k, k=impact_k)
        cost = turnover_cost(turnover, fee, slippage, stamp, impact)
        combo_rets.append(combo - cost)
        bench_rets.append(bench)
        idx_ret = _index_ret(index_fwd, day)
        if idx_ret is not None:
            index_rets.append(idx_ret)
        row: dict[str, object] = {
            "date": str(day)[:10],
            "combo": round(combo - cost, 6),
            "benchmark": round(bench, 6),
            "turnover": round(turnover, 4),
            "cost": round(cost, 6),
            "top": [str(s) for s in picked["symbol"].head(10)],
        }
        if idx_ret is not None:
            row["index"] = round(idx_ret, 6)
        if blocked_buy:
            row["blocked_buy"] = blocked_buy
        if blocked_sell:
            row["blocked_sell"] = blocked_sell
        monthly_rows.append(row)
        last_context = (group, weights, list(row["top"]))

    if last_context is not None and monthly_rows:
        # 最新一期选股的算法分明细（逐因子贡献之和 = 算法分，供界面展示怎么算）
        grp, wts, syms = last_context
        monthly_rows[-1]["detail"] = score_breakdown(
            grp, list(wts), wts, syms, neutralize=neutralize, risk_keys=risk_keys
        )

    equity = np.cumprod([1.0 + r for r in combo_rets])
    bench_equity = np.cumprod([1.0 + r for r in bench_rets])
    if not combo_rets:
        raise ValueError("无可回测期：面板截面均不足（请先下载完整月度数据）")
    metrics = _metrics(combo_rets, bench_rets, index_rets or None, periods_per_year=periods_per_year)
    metrics["avg_turnover"] = round(turnover_total / max(len(combo_rets), 1), 4)
    result = {
        "months": len(combo_rets),
        "skipped_months": skipped,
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
            n_trials=max(1, len(factor_keys)),
            periods_per_year=periods_per_year,
        )
    return result


def _apply_liquidity_floor(group: pd.DataFrame, col: str | None, floor: float) -> pd.DataFrame:
    if not col or col not in group.columns or floor <= 0:
        return group
    cutoff = group[col].quantile(floor)
    return group.loc[group[col] >= cutoff]


def _index_ret(index_fwd: dict | None, day: object) -> float | None:
    if not index_fwd:
        return None
    if day in index_fwd:
        value = index_fwd[day]
    else:
        value = index_fwd.get(pd.Timestamp(str(day)[:10]))
    if value is None or value != value:
        return None
    return float(value)


def _metrics(
    combo_rets: list[float],
    bench_rets: list[float],
    index_rets: list[float] | None = None,
    *,
    periods_per_year: int = 12,
) -> dict[str, float | None]:
    """收益序列 → 年化/回撤/夏普/胜率/超额。

    periods_per_year：年化与夏普的换算基数（M=12 / W=52 / D=252）。
    非月频必须传对，否则年化会被按"月"错误放大/缩小。
    """
    ppy = max(1, int(periods_per_year))
    combo = pd.Series(combo_rets)
    bench = pd.Series(bench_rets)
    if len(combo) < 2:
        return {}
    ann = float((1 + combo).prod() ** (ppy / len(combo)) - 1)
    bench_ann = float((1 + bench).prod() ** (ppy / len(bench)) - 1)
    cum = float((1 + combo).prod() - 1)
    equity = (1 + combo).cumprod()
    mdd = float((equity / equity.cummax() - 1).min())
    vol = float(combo.std() * np.sqrt(ppy))
    sharpe = float(combo.mean() / combo.std() * np.sqrt(ppy)) if combo.std() > 0 else 0.0
    win = float((combo > 0).mean())
    beat = float((combo > bench).mean())
    excess = ann - bench_ann
    out: dict[str, float | None] = {
        "annual_return": round(ann, 4),
        "benchmark_annual": round(bench_ann, 4),
        "excess_annual": round(excess, 4),
        "cum_return": round(cum, 4),
        "max_drawdown": round(mdd, 4),
        "volatility": round(vol, 4),
        "sharpe": round(sharpe, 4),
        "win_rate": round(win, 4),
        "beat_ratio": round(beat, 4),
    }
    if index_rets is not None:
        idx = pd.Series(index_rets, dtype=float)
        covered = int(np.isfinite(idx).sum())
        out["index_coverage"] = covered / len(combo)
        out["index_annual"] = None
        out["excess_vs_index"] = None
        # 缺日期不能当成零收益；只有完整同窗口数据才允许比较年化超额。
        if len(idx) == len(combo) and covered == len(combo):
            idx_ann = float((1 + idx).prod() ** (ppy / len(idx)) - 1)
            out["index_annual"] = round(idx_ann, 4)
            out["excess_vs_index"] = round(ann - idx_ann, 4)
    return out


def run_combo(
    panel: pd.DataFrame,
    factor_keys: list[str],
    ic_report: list[dict[str, object]],
    *,
    top_k: int = 20,
    fee: float = 0.0003,
    slippage: float = 0.0,
    stamp: float = STAMP_DUTY_A,
    train_frac: float | None = None,
    periods_per_year: int = 12,
    account_size: float = 0.0,
    impact_k: float = IMPACT_K,
    max_adv_pct: float = 0.0,
) -> dict[str, object]:
    """完整组合流程：IC 报告 → ICIR 权重 → 月度调仓回测。

    train_frac（可选）：样本外验证模式——用前 train_frac 期的 IC 报告
    定因子与权重，仅在剩余验证段回测（in_sample 权重 + out_sample 表现）。
    """
    if train_frac is not None:
        from mqt.research.factor_refine import split_panel

        train, test = split_panel(panel, train_frac)
        train_report = [
            r for r in _ic_report_on(train, factor_keys) if r["factor"] in factor_keys
        ]
        weights = combo_weights(train_report)
        if not weights:
            raise ValueError("训练段 IC 报告无可用因子")
        out = monthly_rebalance(
            test,
            list(weights.keys()),
            weights,
            top_k=top_k,
            fee=fee,
            slippage=slippage,
            stamp=stamp,
            periods_per_year=periods_per_year,
            account_size=account_size,
            impact_k=impact_k,
            max_adv_pct=max_adv_pct,
        )
        result = {"out_of_sample": out, "train_months": len(sorted(train["date"].unique()))}
        result["weights"] = {
            k: round(v, 4)
            for k, v in sorted(weights.items(), key=lambda t: abs(t[1]), reverse=True)
        }
        return result

    weights = combo_weights([r for r in ic_report if r["factor"] in factor_keys])
    if not weights:
        raise ValueError("IC 报告无可用因子")
    result = monthly_rebalance(
        panel,
        list(weights.keys()),
        weights,
        top_k=top_k,
        fee=fee,
        slippage=slippage,
        stamp=stamp,
        periods_per_year=periods_per_year,
        account_size=account_size,
        impact_k=impact_k,
        max_adv_pct=max_adv_pct,
    )
    result["weights"] = {
        k: round(v, 4) for k, v in sorted(weights.items(), key=lambda t: abs(t[1]), reverse=True)
    }
    return result


def _ic_report_on(panel: pd.DataFrame, factor_keys: list[str]) -> list[dict[str, object]]:
    """面板子集上的 IC 报告（避免循环 import：延迟加载）。"""
    from mqt.expressions.engine import FactorDef
    from mqt.research.cross_section import cross_sectional_ic_report

    factors = [FactorDef(key=k, name=k, expression="x") for k in factor_keys]
    return cross_sectional_ic_report(panel, factors, min_abs_ic=0.0)
