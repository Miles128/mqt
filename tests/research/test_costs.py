"""A 股调仓成本：双边佣金 + 单边印花税 + 开根号律冲击。"""

from __future__ import annotations

import math

import pandas as pd

from mqt.research.costs import (
    IMPACT_K,
    STAMP_DUTY_A,
    capacity_limit,
    cost_model,
    mean_impact,
    turnover_cost,
)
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


def test_mean_impact_matches_square_root_law() -> None:
    """单边冲击 = k·日波动·√(单票成交金额 ÷ 该股 20 日均成交额)。"""
    vol_annual = [0.4, 0.4]  # 面板 vol20 列：年化波动
    adv_yi = [2.0, 2.0]  # 面板 liquidity 列：20 日均成交额，亿元
    # 100 万账户、top_k=2 → 单票 50 万；参与率 5e5/2e8 = 0.25%
    expected = 0.5 * (0.4 / math.sqrt(252.0)) * math.sqrt(5e5 / 2e8)
    got = mean_impact(vol_annual, adv_yi, account_size=1e6, top_k=2, k=0.5)
    assert abs(got - expected) < 1e-12
    # √V：账户翻倍 → 冲击只涨 √2 倍
    doubled = mean_impact(vol_annual, adv_yi, account_size=2e6, top_k=2, k=0.5)
    assert abs(doubled / got - math.sqrt(2.0)) < 1e-9


def test_mean_impact_degrades_to_zero_not_nan() -> None:
    """account_size=0 必须逐位关闭；个别票缺成交额不能把整期成本变成 NaN。"""
    assert mean_impact([0.4], [2.0], account_size=0.0, top_k=2, k=0.5) == 0.0
    only_known = mean_impact([0.4, 0.4], [2.0, 2.0], account_size=1e6, top_k=2, k=0.5)
    with_gaps = mean_impact([0.4, float("nan")], [2.0, 0.0], account_size=1e6, top_k=2, k=0.5)
    assert abs(with_gaps - only_known) < 1e-12


def test_turnover_cost_scales_impact_both_sides() -> None:
    """换手 t 的冲击 = t × 2 × 单边冲击率（卖出旧票 + 买入新票）。"""
    assert abs(turnover_cost(0.5, fee=0.0, slippage=0.0, stamp=0.0, impact=0.001) - 0.001) < 1e-12
    assert abs(
        turnover_cost(1.0, fee=0.0003, slippage=0.0, impact=0.001)
        - (0.0006 + STAMP_DUTY_A + 0.002)
    ) < 1e-12


def _impact_panel() -> pd.DataFrame:
    """6 只同波动、同成交额的票，3 个月；打分恒定 → 只有首月换手 1。"""
    rows: list[dict[str, object]] = []
    for m in range(3):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        for i, sym in enumerate(["S1", "S2", "S3", "S4", "S5", "S6"]):
            rows.append(
                {
                    "date": day,
                    "symbol": sym,
                    "fwd_ret": (i + 1) * 0.01,
                    "mom": float(i),
                    "vol20": 0.4,
                    "liquidity": 2.0,
                }
            )
    return pd.DataFrame(rows)


def test_monthly_rebalance_charges_impact_only_on_rebalance() -> None:
    panel = _impact_panel()
    kwargs = {"top_k": 2, "fee": 0.0, "slippage": 0.0, "stamp": 0.0, "neutralize": False}
    free = monthly_rebalance(panel, ["mom"], {"mom": 1.0}, **kwargs)  # type: ignore[arg-type]
    paid = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, account_size=1e6, impact_k=0.5, **kwargs  # type: ignore[arg-type]
    )
    side = 0.5 * (0.4 / math.sqrt(252.0)) * math.sqrt((1e6 / 2) / 2e8)
    # 月度行里的 combo 落 6 位小数，容差按量化误差取
    assert abs(free["monthly"][0]["combo"] - paid["monthly"][0]["combo"] - 2 * side) < 1e-6
    assert free["monthly"][1]["combo"] == paid["monthly"][1]["combo"]
    assert abs(paid["monthly"][0]["cost"] - 2 * side) < 1e-6
    assert free["monthly"][0]["cost"] == 0.0


def test_cost_model_reports_the_active_knobs() -> None:
    assert cost_model(0.0) == {
        "account_size": 0.0,
        "impact_k": IMPACT_K,
        "stamp": STAMP_DUTY_A,
    }
    assert cost_model(2e6, impact_k=0.4, stamp=0.0) == {
        "account_size": 2e6,
        "impact_k": 0.4,
        "stamp": 0.0,
    }


def test_monthly_rebalance_echoes_cost_model() -> None:
    panel = _impact_panel()
    kwargs = {"top_k": 2, "fee": 0.0, "slippage": 0.0, "stamp": 0.0, "neutralize": False}
    default = monthly_rebalance(panel, ["mom"], {"mom": 1.0}, **kwargs)  # type: ignore[arg-type]
    paid = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, account_size=1e6, **kwargs  # type: ignore[arg-type]
    )
    assert default["cost_model"]["account_size"] == 0.0
    assert paid["cost_model"] == {"account_size": 1e6, "impact_k": IMPACT_K, "stamp": 0.0}


def test_capacity_limit_excludes_illiquid_names() -> None:
    group = pd.DataFrame(
        {
            "symbol": ["S1", "S2", "S3", "S4"],
            "score": [4.0, 3.0, 2.0, 1.0],
            "liquidity": [2.0, 1.0, 0.1, 0.01],
        }
    )
    kept = capacity_limit(
        group, account_size=1e7, top_k=2, max_adv_pct=0.1
    )
    assert list(kept["symbol"]) == ["S1", "S2"]


def test_capacity_limit_falls_back_when_too_few_eligible() -> None:
    group = pd.DataFrame(
        {"symbol": ["S1", "S2", "S3"], "liquidity": [0.01, 0.01, 2.0]}
    )
    kept = capacity_limit(group, account_size=1e8, top_k=3, max_adv_pct=0.1)
    assert len(kept) == 3


def test_monthly_rebalance_capacity_changes_selection() -> None:
    rows: list[dict[str, object]] = []
    for m in range(3):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        for i, sym in enumerate(["S1", "S2", "S3", "S4", "S5", "S6"]):
            rows.append(
                {
                    "date": day,
                    "symbol": sym,
                    "fwd_ret": 0.01,
                    "mom": float(i),
                    "liquidity": [2.0, 1.0, 0.5, 0.1, 0.05, 0.01][i],
                    "vol20": 0.4,
                }
            )
    panel = pd.DataFrame(rows)
    free = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, top_k=2, fee=0.0, neutralize=False
    )
    capped = monthly_rebalance(
        panel,
        ["mom"],
        {"mom": 1.0},
        top_k=2,
        fee=0.0,
        neutralize=False,
        account_size=1e7,
        max_adv_pct=0.1,
    )
    assert free["monthly"][0]["top"][:2] == ["S6", "S5"]
    assert capped["monthly"][0]["top"][:2] == ["S3", "S2"]
    assert capped["capacity_model"] == {"max_adv_pct": 0.1}
    assert 0.0 <= capped["validation"]["deflated_sharpe"] <= 1.0
