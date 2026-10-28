"""5000 只 + 日频收益：事件驱动调仓与急跌风险层。

A. 调仓节奏（选股用周频因子，收益用日频收盘）
   - monthly：每月最后一个周截面调仓（现行月频近似）
   - event：状态翻转后连续 N 周确认，再调仓
   - weekly：每周调仓
B. 急跌风险层（叠加在 A 的日收益上）
   - 5 日跌 8% → 30% 仓位 10 天
   - 20 日跌 12% → 50% 仓位 20 天
   - 距 60 日高点回撤 10% → 50%，直到站回 10 日线
"""

from __future__ import annotations

import sqlite3
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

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
ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "mqt.db"


def _state_at(regime: pd.Series, day: object) -> str | None:
    ts = pd.Timestamp(str(day)[:10])
    if ts in regime.index:
        return str(regime.loc[ts])
    prior = regime.index[regime.index <= ts]
    return str(regime.loc[prior[-1]]) if len(prior) else None


def _pick(group: pd.DataFrame, keys: list[str], weights: dict[str, float]) -> pd.DataFrame:
    score = _monthly_score(group, keys, weights)
    work = group.assign(score=score).dropna(subset=["score"])
    return work.sort_values("score", ascending=False).head(TOP_K)


def _daily_returns(symbols: list[str], start: str) -> pd.DataFrame:
    placeholders = ",".join("?" for _ in symbols)
    con = sqlite3.connect(DB)
    try:
        frame = pd.read_sql_query(
            f"select symbol, date, close from bars where symbol in ({placeholders}) and date >= ?",
            con,
            params=[*symbols, start],
        )
    finally:
        con.close()
    frame["date"] = pd.to_datetime(frame["date"])
    wide = frame.pivot(index="date", columns="symbol", values="close").sort_index()
    return wide.ffill().pct_change()


def _index_returns() -> pd.Series:
    with SessionLocal() as db:
        rows = get_bars(db, "H00300", limit=6000, adjust="none")
    frame = pd.DataFrame(rows)
    frame["date"] = pd.to_datetime(frame["date"])
    close = frame.set_index("date")["close"].astype(float)
    return close.pct_change()


def _simulate(
    panel: pd.DataFrame,
    dates: list[str],
    regime: pd.Series,
    weights: dict[str, dict[str, float]],
    rets: pd.DataFrame,
    mode: str,
    confirm: int = 1,
) -> pd.Series:
    """返回逐日组合收益（已扣调仓成本）。"""
    dates = [d for d in dates if d in set(panel["date"])]
    holdings: set[str] = set()
    state: str | None = None
    pending: str | None = None
    pending_n = 0
    prev: set[str] = set()
    out: list[tuple[pd.Timestamp, float]] = []

    for idx, day in enumerate(dates):
        ts = pd.Timestamp(str(day)[:10])
        cur = _state_at(regime, day)
        if cur not in KEYS:
            continue
        month = str(day)[:7]
        last_of_month = idx + 1 >= len(dates) or str(dates[idx + 1])[:7] != month
        need = not holdings
        if not need and mode == "event":
            if cur != state:
                pending_n = pending_n + 1 if pending == cur else 1
                pending = cur
            else:
                pending, pending_n = None, 0
            need = pending_n >= confirm
        elif not need and mode == "weekly":
            need = True
        elif not need and mode == "monthly":
            need = last_of_month

        cost = 0.0
        if need:
            group = panel[panel["date"] == day]
            if len(group) < TOP_K:
                continue
            picked = _pick(group, [k for k in KEYS[cur] if k in panel.columns], weights[cur])
            new = set(picked["symbol"])
            if new:
                overlap = len(prev & new)
                turnover = 1.0 - overlap / max(len(prev), 1)
                impact = section_impact(picked, account_size=ACCOUNT, top_k=TOP_K, k=IMPACT_K)
                cost = turnover_cost(turnover, 0.0003, 0.0, STAMP_DUTY_A, impact)
                holdings, prev, state = new, new, cur
                pending, pending_n = None, 0

        # 下一周截面之前的日收益
        next_ts = pd.Timestamp(str(dates[idx + 1])[:10]) if idx + 1 < len(dates) else ts
        window = rets.index[(rets.index > ts) & (rets.index <= next_ts)]
        if not holdings or len(window) == 0:
            continue
        if cost:
            out.append((ts, -cost))
        sub = rets.loc[window, [s for s in holdings if s in rets.columns]]
        if sub.empty:
            continue
        for when, val in sub.mean(axis=1, skipna=True).items():
            if np.isfinite(val):
                out.append((when, float(val)))
    if not out:
        return pd.Series(dtype=float)
    series = pd.Series(dict(out)).sort_index()
    return series[~series.index.duplicated(keep="first")]


def _metrics(rets: pd.Series, bench: pd.Series) -> dict[str, float]:
    r = rets.dropna()
    b = bench.reindex(r.index).ffill().fillna(0)
    equity = (1 + r).cumprod()
    dd = float((equity / equity.cummax() - 1).min())
    ann = float(equity.iloc[-1] ** (252 / len(r)) - 1)
    bench_ann = float((1 + b).prod() ** (252 / len(b)) - 1)
    sharpe = float(r.mean() / r.std(ddof=1) * np.sqrt(252)) if r.std(ddof=1) > 0 else 0.0
    return {
        "days": len(r),
        "annual": ann,
        "bench": bench_ann,
        "excess": ann - bench_ann,
        "dd": dd,
        "sharpe": sharpe,
        "calmar": ann / abs(dd) if dd else float("nan"),
    }


def _print(name: str, rets: pd.Series, bench: pd.Series) -> None:
    m = _metrics(rets, bench)
    print(
        f"{name:<18} 日数 {m['days']:>4} · 年化 {m['annual']:+.2%} · 池 {m['bench']:+.2%} · "
        f"超额 {m['excess']:+.2%} · 回撤 {m['dd']:+.2%} · Sharpe {m['sharpe']:.2f} · Calmar {m['calmar']:.2f}"
    )


def _overlay(
    base: pd.Series,
    index_ret: pd.Series,
    rule: str,
    exposure: float,
    hold_days: int,
) -> pd.Series:
    idx = index_ret.reindex(base.index).ffill().fillna(0)
    close = (1 + idx).cumprod()
    trigger = pd.Series(False, index=idx.index)
    if rule == "ret5":
        trigger = close.pct_change(5) <= -0.08
    elif rule == "ret20":
        trigger = close.pct_change(20) <= -0.12
    elif rule == "dd60":
        trigger = close / close.rolling(60, min_periods=20).max() - 1 <= -0.10
    exp = pd.Series(1.0, index=idx.index)
    active = 0
    for i, (day, hit) in enumerate(trigger.items()):
        if hit and active <= 0:
            active = hold_days
        if active > 0:
            exp.loc[day] = exposure
            active -= 1
    # 触发日收盘才知道信号，暴露从下一交易日起生效
    return base * exp.shift(1).fillna(1.0)


def main() -> int:
    with SessionLocal() as db:
        symbols = universe_symbols(db, 5000, None)
        factors, _ = resolve_factors(db)
        factors, _ = [
            f
            for f in factors
            if f.key
            in set(_DEFAULT_BULL_KEYS) | set(_DEFAULT_CHOP_KEYS) | set(_DEFAULT_BEAR_KEYS)
            | {"vol", "vol20", "market_cap"}
        ], []
        panel = get_cross_panel(
            db, symbols, factors, start="20140101", horizon=5, freq="W", workers=6,
            fundamental_cols=("total_mv", "pb"),
        )
        if panel is None or panel.empty:
            raise SystemExit("周频面板为空")
        bench = pd.DataFrame(get_bars(db, "000300", limit=6000))
        regime = regime_labels3(bench, band_pct=0.02, confirm_days=3)
        regime.index = pd.to_datetime(regime.index)

    train, test = split_panel(panel, TRAIN_FRAC)
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0.0)
    weights = {
        key: combo_weights([r for r in report if r["factor"] in KEYS[key]])
        for key in KEYS
    }
    dates = sorted(test["date"].unique())
    start = str(dates[0])[:10]
    print(f"面板 {panel.shape} · 样本外 {len(dates)} 周 · {start} → {str(dates[-1])[:10]}")

    rets = _daily_returns(sorted(set(panel["symbol"])), start)
    bench_daily = rets.mean(axis=1, skipna=True)
    index_ret = _index_returns().reindex(rets.index).fillna(0)

    results = {}
    for mode, confirm, label in (
        ("monthly", 1, "月末调仓"),
        ("event", 4, "事件+4周"),
        ("event", 1, "事件即时"),
        ("weekly", 1, "每周调仓"),
    ):
        series = _simulate(panel, dates, regime, weights, rets, mode, confirm)
        results[label] = series
        _print(label, series, bench_daily)

    print("\n急跌风险层（叠加在月末调仓上）：")
    base = results["月末调仓"]
    for name, rule, exp, days in (
        ("5日-8% → 30%/10天", "ret5", 0.3, 10),
        ("20日-12% → 50%/20天", "ret20", 0.5, 20),
        ("距60日高-10% → 50%/20天", "dd60", 0.5, 20),
    ):
        over = _overlay(base, index_ret, rule, exp, days)
        _print(name, over, bench_daily)

    print("\n急跌风险层（叠加在事件+4周上）：")
    base = results["事件+4周"]
    for name, rule, exp, days in (
        ("5日-8% → 30%/10天", "ret5", 0.3, 10),
        ("20日-12% → 50%/20天", "ret20", 0.5, 20),
    ):
        over = _overlay(base, index_ret, rule, exp, days)
        _print(name, over, bench_daily)
    return 0


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    raise SystemExit(main())
