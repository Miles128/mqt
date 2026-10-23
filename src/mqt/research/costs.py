"""组合/择时调仓成本：双边佣金与滑点 + A 股卖出印花税 + 开根号律冲击。"""

from __future__ import annotations

import math
from collections.abc import Sequence

STAMP_DUTY_A = 0.0005

# 冲击系数：单次成交、以日波动为单位，经验值 ~0.5
IMPACT_K = 0.5


def mean_impact(
    vol_annual: Sequence[float],
    adv_yi: Sequence[float],
    *,
    account_size: float,
    top_k: int,
    k: float = IMPACT_K,
) -> float:
    """本批成交的平均单边冲击成本率（占成交金额的比例）。

    开根号律：k · 日波动 · √(单票成交金额 ÷ 该股 20 日均成交额)。
    入参直接取面板列——vol_annual=vol20（年化），adv_yi=liquidity
    （amount.rolling(20).mean()/1e8，即亿元日均成交额）。
    account_size=0 关闭；缺列/缺值的票跳过而不是把整期变成 NaN。
    """
    if account_size <= 0 or top_k <= 0 or k <= 0:
        return 0.0
    import numpy as np

    vol = np.asarray(vol_annual, dtype=float)
    adv = np.asarray(adv_yi, dtype=float) * 1e8
    ok = np.isfinite(vol) & np.isfinite(adv) & (vol > 0) & (adv > 0)
    if not ok.any():
        return 0.0
    participation = (float(account_size) / int(top_k)) / adv[ok]
    daily_vol = vol[ok] / math.sqrt(252.0)
    return float(np.mean(float(k) * daily_vol * np.sqrt(participation)))


def capacity_limit(
    group,
    /,
    *,
    account_size: float,
    top_k: int,
    max_adv_pct: float = 0.0,
    adv_col: str = "liquidity",
):
    """容量约束：单票成交额不得超过该股日均成交额的 max_adv_pct。

    这是冲击成本反馈到选股的最直接形式：账户越大、top_k 越少，单票
    目标金额越高；达不到流动性门槛的票不进入候选。若合格票不足 top_k，
    回退到原始候选（避免整期空仓），由调用方在结果里标注。
    """
    if max_adv_pct <= 0 or account_size <= 0 or top_k <= 0:
        return group
    columns = getattr(group, "columns", ())
    if adv_col not in columns:
        return group

    adv_yuan = group[adv_col].astype(float) * 1e8
    target = float(account_size) / int(top_k)
    eligible = group.loc[adv_yuan * float(max_adv_pct) >= target]
    return eligible if len(eligible) >= top_k else group


def section_impact(
    picked, /, *, account_size: float, top_k: int, k: float = IMPACT_K
) -> float:
    """本期买入票的平均单边冲击率：直接吃面板的 vol20 / liquidity 两列。

    picked 是选出的截面行（DataFrame）；面板没带这两列时返回 0（不扣冲击）。
    """
    columns = getattr(picked, "columns", ())

    def column(name: str) -> list[float]:
        return [] if name not in columns else list(picked[name])

    return mean_impact(
        column("vol20"),
        column("liquidity"),
        account_size=account_size,
        top_k=top_k,
        k=k,
    )


def cost_model(
    account_size: float,
    impact_k: float = IMPACT_K,
    stamp: float = STAMP_DUTY_A,
) -> dict[str, float]:
    """结果里回传本次用的成本口径，便于复核「扣了多少钱、按什么规模」。"""
    return {
        "account_size": float(account_size),
        "impact_k": float(impact_k),
        "stamp": float(stamp),
    }


def turnover_cost(
    turnover: float,
    fee: float,
    slippage: float,
    stamp: float = STAMP_DUTY_A,
    impact: float = 0.0,
) -> float:
    """换手 t 的总成本率：双边佣金/滑点/冲击 + 卖出单边印花税。

    impact 是单边冲击率；一次替换 = 卖出旧票 + 买入新票，故乘 2。
    """
    return float(turnover) * (
        2.0 * (float(fee) + float(slippage) + float(impact)) + float(stamp)
    )
