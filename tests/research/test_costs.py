"""A 股调仓成本：双边佣金 + 单边印花税。"""

from __future__ import annotations

import pandas as pd

from mqt.research.costs import STAMP_DUTY_A, turnover_cost
from mqt.research.factor_combo import monthly_rebalance


def _panel() -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for m in range(4):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        for i, sym in enumerate(["S1", "S2", "S3", "S4", "S5", "S6"]):
            rows.append(
                {
                    "date": day,
                    "symbol": sym,
                    "fwd_ret": (i + 1) * 0.01,
                    "mom": float(i),
                }
            )
    return pd.DataFrame(rows)


def test_turnover_cost_adds_stamp_once() -> None:
    # 换手 100%：买+卖佣金 + 卖出印花税
    assert abs(turnover_cost(1.0, fee=0.0003, slippage=0.0) - (0.0006 + STAMP_DUTY_A)) < 1e-12
    assert turnover_cost(0.0, fee=0.0003, slippage=0.0) == 0.0
    assert abs(turnover_cost(1.0, fee=0.0, slippage=0.0, stamp=0.0)) < 1e-12


def test_monthly_rebalance_default_stamp_hits_first_month() -> None:
    panel = _panel()
    free = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, top_k=2, fee=0.0, slippage=0.0, stamp=0.0
    )
    taxed = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, top_k=2, fee=0.0, slippage=0.0
    )
    # 首月换手 1，只扣印花税；其后换手 0
    assert abs(free["monthly"][0]["combo"] - taxed["monthly"][0]["combo"] - STAMP_DUTY_A) < 1e-9
    assert abs(free["monthly"][1]["combo"] - taxed["monthly"][1]["combo"]) < 1e-9
