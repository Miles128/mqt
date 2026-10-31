"""更长样本 + 事前波动率目标：事件+4 周是否只是 2023-2026 的产物？

- 训练 2014-2018（tf=0.4），样本外 2018-2026，5000 只周频因子 + 日频收益
- 对比月末调仓 / 事件+4 周
- 叠加事前波动率目标：用过去 20 日已实现波动缩放仓位（不加杠杆，最高 100%）
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from event_crash_study import KEYS, _daily_returns, _print, _simulate  # noqa: E402, I001

from mqt.api.routes.mining_signals import (  # noqa: E402
    _DEFAULT_BEAR_KEYS,
    _DEFAULT_BULL_KEYS,
    _DEFAULT_CHOP_KEYS,
)
from mqt.data.warehouse import get_bars  # noqa: E402
from mqt.db.session import SessionLocal  # noqa: E402
from mqt.research.cross_section import cross_sectional_ic_report  # noqa: E402
from mqt.research.factor_combo import combo_weights  # noqa: E402
from mqt.research.factor_refine import split_panel  # noqa: E402
from mqt.research.factor_service import get_cross_panel, resolve_factors, universe_symbols  # noqa: E402
from mqt.research.regime_combo import regime_labels3  # noqa: E402

TRAIN_FRAC = 0.4


def _vol_target(rets: pd.Series, target: float, window: int = 20, cap: float = 1.0) -> pd.Series:
    vol = rets.rolling(window, min_periods=10).std() * np.sqrt(252)
    exposure = (target / vol).clip(0.0, cap).shift(1).fillna(0.0)
    return rets * exposure


def main() -> int:
    with SessionLocal() as db:
        symbols = universe_symbols(db, 5000, None)
        factors, _ = resolve_factors(db)
        factors = [
            f
            for f in factors
            if f.key in set(_DEFAULT_BULL_KEYS) | set(_DEFAULT_CHOP_KEYS) | set(_DEFAULT_BEAR_KEYS)
            | {"vol", "vol20", "market_cap"}
        ]
        panel = get_cross_panel(
            db, symbols, factors, start="20140101", horizon=5, freq="W", workers=1,
            fundamental_cols=("total_mv", "pb"),
        )
        if panel is None or panel.empty:
            raise SystemExit("周频面板为空")
        bench = pd.DataFrame(get_bars(db, "000300", limit=6000))
        regime = regime_labels3(bench, band_pct=0.02, confirm_days=3)
        regime.index = pd.to_datetime(regime.index)

    train, test = split_panel(panel, TRAIN_FRAC)
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0.0)
    weights = {key: combo_weights([r for r in report if r["factor"] in KEYS[key]]) for key in KEYS}
    dates = sorted(test["date"].unique())
    start = str(dates[0])[:10]
    print(f"训练 2014-2018 · 样本外 {len(dates)} 周 · {start} → {str(dates[-1])[:10]}")

    rets = _daily_returns(sorted(set(panel["symbol"])), start)
    bench_daily = rets.mean(axis=1, skipna=True)

    series = {}
    for mode, confirm, label in (("monthly", 1, "月末调仓"), ("event", 4, "事件+4周")):
        s = _simulate(panel, dates, regime, weights, rets, mode, confirm)
        series[label] = s
        _print(label, s, bench_daily)

    base = series["事件+4周"]
    vol = base.rolling(20, min_periods=10).std() * np.sqrt(252)
    exp = (0.15 / vol).clip(0.0, 1.0)
    print(f"  波动诊断：年化波动 中位 {vol.median():.0%} / 90分位 {vol.quantile(0.9):.0%}；"
          f"15% 目标下平均仓位 {exp.mean():.0%}")

    print("\n事前波动率目标（过去 20 日已实现波动，最高满仓）：")
    for label, base in series.items():
        for target in (0.10, 0.15, 0.20, 0.25):
            over = _vol_target(base, target)
            _print(f"{label} · 目标{int(target * 100)}%", over, bench_daily)
    return 0


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    raise SystemExit(main())
