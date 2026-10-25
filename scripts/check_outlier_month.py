"""排查单月超额异常：2025-01-27 组合 +32.2% vs 池 +11.1%。

输出该期持仓的 fwd_ret 明细，并对涨幅最大的票回看区间内日线（是否停牌/复权跳变/
一字板无法买入）。
"""

from __future__ import annotations

import pandas as pd

from mqt.api.routes.mining_common import _split_fundamental_factors
from mqt.api.routes.mining_signals import (
    _DEFAULT_BEAR_KEYS,
    _DEFAULT_BULL_KEYS,
    _DEFAULT_CHOP_KEYS,
    _merge_lhb_to_panel,
)
from mqt.config import DATA_START
from mqt.data.warehouse import get_bars
from mqt.db.session import SessionLocal
from mqt.research.cross_section import cross_sectional_ic_report
from mqt.research.factor_combo import _monthly_score, combo_weights
from mqt.research.factor_refine import split_panel
from mqt.research.factor_service import get_cross_panel, resolve_factors, universe_symbols
from mqt.research.regime_combo import regime_labels3

DATES = ("2025-01-27", "2021-08-31", "2023-10-31")

if __name__ == "__main__":
    with SessionLocal() as db:
        symbols = universe_symbols(db, 5000, None)
        factors, _ = resolve_factors(db)
        factors, _ = _split_fundamental_factors(factors, ("pb",))
        panel = get_cross_panel(
            db, symbols, factors, start=DATA_START, horizon=20, freq="M", fundamental_cols=("pb",)
        )
        panel = _merge_lhb_to_panel(db, panel, DATA_START, freq="M")
        bench = pd.DataFrame(get_bars(db, "000300", limit=5000))
        regime = regime_labels3(bench, band_pct=0.02, confirm_days=3)
        regime.index = pd.to_datetime(regime.index)

    train, test = split_panel(panel, 0.6)
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0.0)
    weights = {
        "bull": combo_weights([r for r in report if r["factor"] in _DEFAULT_BULL_KEYS]),
        "chop": combo_weights([r for r in report if r["factor"] in _DEFAULT_CHOP_KEYS]),
        "bear": combo_weights([r for r in report if r["factor"] in _DEFAULT_BEAR_KEYS]),
    }
    key_sets = {"bull": _DEFAULT_BULL_KEYS, "chop": _DEFAULT_CHOP_KEYS, "bear": _DEFAULT_BEAR_KEYS}

    for day in DATES:
        group = test[test["date"] == day]
        state = regime.get(pd.Timestamp(day))
        keys = [k for k in key_sets[state] if k in test.columns]
        score = _monthly_score(group, keys, weights[state])
        group = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
        picked = group.sort_values("score", ascending=False).head(30)
        print(f"\n=== {day} {state} 组合 {picked['fwd_ret'].mean():+.2%} 池 {test[test['date']==day]['fwd_ret'].mean():+.2%}")
        print(picked[["symbol", "fwd_ret", "score"]].head(10).to_string(index=False))
        worst = picked.nlargest(3, "fwd_ret")
        for _, row in worst.iterrows():
            with SessionLocal() as db:
                bars = get_bars(db, row["symbol"], limit=5000)
            frame = pd.DataFrame(bars)
            if frame.empty:
                print(f"  {row['symbol']} 无日线")
                continue
            frame["date"] = pd.to_datetime(frame["date"])
            window = frame[(frame["date"] >= pd.Timestamp(day)) & (frame["date"] <= pd.Timestamp(day) + pd.Timedelta(days=45))]
            print(f"  {row['symbol']} fwd={row['fwd_ret']:+.2%} 窗口 {len(window)} 根")
            print(window[["date", "open", "close", "high", "low", "volume"]].head(8).to_string(index=False))
