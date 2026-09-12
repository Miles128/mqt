"""组合/择时调仓成本：双边佣金与滑点 + A 股卖出印花税。"""

from __future__ import annotations

STAMP_DUTY_A = 0.0005


def turnover_cost(
    turnover: float,
    fee: float,
    slippage: float,
    stamp: float = STAMP_DUTY_A,
) -> float:
    return float(turnover) * (2.0 * (float(fee) + float(slippage)) + float(stamp))
