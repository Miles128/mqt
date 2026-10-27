"""事件驱动调仓 vs 定期调仓：市场状态翻转当天就换因子集，值不值？

- 数据：周频面板（1500 只，2018 起，预测 5 日）
- 状态：三态 regime（±2% 带 + 连续 3 日确认），按周截面日取值
- 三种模式：
  A. 事件驱动：状态翻转的那一周收盘调仓，其余时间持有不动
  B. 每周调仓
  C. 月末周调仓（现行月频的近似）
- 统一扣除换手成本；比较年化、对池超额、回撤、换手、调仓次数

用法：uv run python scripts/event_rebalance.py
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from mqt.api.routes.mining_common import _split_fundamental_factors
from mqt.api.routes.mining_signals import (
    _DEFAULT_BEAR_KEYS,
    _DEFAULT_BULL_KEYS,
    _DEFAULT_CHOP_KEYS,
)
from mqt.data.warehouse import get_bars
from mqt.db.session import SessionLocal
from mqt.research.costs import IMPACT_K, STAMP_DUTY_A, section_impact, turnover_cost
from mqt.research.cross_section import cross_sectional_ic_report
from mqt.research.factor_combo import _monthly_score, combo_weights
from mqt.research.factor_refine import split_panel
from mqt.research.factor_service import get_cross_panel, resolve_factors, universe_symbols
from mqt.research.regime_combo import regime_labels3

TOP_K = 30
TRAIN_FRAC = 0.6
ACCOUNT = 1_000_000
KEYS = {"bull": _DEFAULT_BULL_KEYS, "chop": _DEFAULT_CHOP_KEYS, "bear": _DEFAULT_BEAR_KEYS}


def _ann(vals: list[float], periods: int = 52) -> float:
    arr = np.array([v for v in vals if np.isfinite(v)])
    if len(arr) == 0:
        return float("nan")
    return float(np.prod(1 + arr) ** (periods / len(arr)) - 1)


def _stats(name: str, rets: list[float], bench: list[float], turnover: list[float], rebalances: int):
    arr = np.array(rets)
    mask = np.isfinite(arr) & np.isfinite(np.array(bench))
    arr = arr[mask]
    bench_arr = np.array(bench)[mask]
    equity = np.cumprod(1 + arr)
    dd = float((equity / np.maximum.accumulate(equity) - 1).min())
    sharpe = float(arr.mean() / arr.std(ddof=1) * np.sqrt(52)) if arr.std(ddof=1) > 0 else 0.0
    print(
        f"{name:<10} 期数 {len(arr):>3} · 年化 {_ann(rets):+.2%} · 池 {_ann(bench_arr):+.2%} · "
        f"超额 {_ann(rets) - _ann(bench_arr):+.2%} · 回撤 {dd:+.2%} · Sharpe {sharpe:.2f} · "
        f"换手 {np.mean(turnover):.0%} · 调仓 {rebalances} 次"
    )


def _pick(group: pd.DataFrame, keys: list[str], weights: dict[str, float]) -> pd.DataFrame:
    score = _monthly_score(group, keys, weights)
    work = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
    return work.sort_values("score", ascending=False).head(TOP_K)


def _simulate(
    panel: pd.DataFrame,
    regime: pd.Series,
    weights: dict[str, dict[str, float]],
    mode: str,
    persist: int = 1,
) -> tuple[list[float], list[float], list[float], int]:
    dates = sorted(panel["date"].unique())
    prev_held: set[str] = set()
    held: set[str] = set()
    state: str | None = None
    rets: list[float] = []
    bench: list[float] = []
    turns: list[float] = []
    rebalances = 0
    next_month = None
    pending: str | None = None
    pending_weeks = 0

    for idx, day in enumerate(dates):
        cur = regime.get(pd.Timestamp(str(day)[:10]))
        if cur not in KEYS:
            continue
        group = panel[panel["date"] == day]
        if len(group) < TOP_K:
            continue
        month = str(day)[:7]
        last_of_month = idx + 1 >= len(dates) or str(dates[idx + 1])[:7] != month

        need = not held
        if mode == "event":
            if cur != state:
                pending = cur if pending != cur else pending
                pending_weeks = pending_weeks + 1 if pending == cur else 1
            else:
                pending, pending_weeks = None, 0
            if pending_weeks >= persist:
                need = True
        elif mode == "weekly":
            need = True
        elif mode == "monthly":
            need = need or (last_of_month and month != next_month)
            if last_of_month:
                next_month = month

        cost = 0.0
        if need:
            picked = _pick(group, KEYS[cur], weights[cur])
            new_held = set(picked["symbol"])
            if new_held:
                overlap = len(prev_held & new_held)
                turnover = 1.0 - overlap / max(len(prev_held), 1)
                impact = section_impact(picked, account_size=ACCOUNT, top_k=TOP_K, k=IMPACT_K)
                cost = turnover_cost(turnover, 0.0003, 0.0, STAMP_DUTY_A, impact)
                turns.append(turnover)
                prev_held = new_held
                held = new_held
                state = cur
                rebalances += 1
        if not held:
            continue

        rows = group[group["symbol"].isin(held)]
        port = float(rows["fwd_ret"].mean()) if len(rows) else 0.0
        if not np.isfinite(port):
            port = 0.0
        rets.append(port - cost)
        bench.append(float(group["fwd_ret"].mean()))
    return rets, bench, turns, rebalances


def main() -> int:
    with SessionLocal() as db:
        symbols = universe_symbols(db, 1500, None)
        factors, _ = resolve_factors(db)
        factors, _ = _split_fundamental_factors(factors, ("total_mv",))
        panel = get_cross_panel(
            db, symbols, factors, start="20180101", horizon=5, freq="W",
            fundamental_cols=("total_mv",),
        )
        if panel is None or panel.empty:
            raise SystemExit("周频面板为空")
        bench = pd.DataFrame(get_bars(db, "000300", limit=5000))
        regime = regime_labels3(bench, band_pct=0.02, confirm_days=3)
        regime.index = pd.to_datetime(regime.index)

    train, test = split_panel(panel, TRAIN_FRAC)
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0.0)
    weights = {
        key: combo_weights([r for r in report if r["factor"] in KEYS[key]])
        for key in KEYS
    }
    print(f"周频样本外：{test['date'].nunique()} 周 · {test['date'].min()} → {test['date'].max()}")
    print(f"状态翻转次数：{sum(1 for i in range(1, len(regime)) if regime.iloc[i] != regime.iloc[i-1])}（全历史）")
    for mode, label, persist in (
        ("event", "事件驱动", 1),
        ("event", "事件+2周确认", 2),
        ("event", "事件+4周确认", 4),
        ("weekly", "每周调仓", 1),
        ("monthly", "月末周", 1),
    ):
        rets, bench_rets, turns, count = _simulate(test, regime, weights, mode, persist)
        _stats(label, rets, bench_rets, turns or [0.0], count)
    return 0


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    raise SystemExit(main())
