"""live 口径：中性化打分、流动性下限、指数对照、持有期对齐标签。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.factor_combo import _monthly_score, monthly_rebalance
from mqt.research.factor_refine import neutralize_cross_section
from mqt.research.factor_timing import (
    LIVE_HOLD_MONTHS,
    LIVE_HORIZON,
    LIVE_TOP_K,
    hold_aligned_horizon,
)


def test_hold_aligned_horizon_matches_quarterly_hold() -> None:
    assert hold_aligned_horizon(1) == 20
    assert hold_aligned_horizon(3) == 60
    assert hold_aligned_horizon(3, explicit=20) == 20
    assert LIVE_HOLD_MONTHS == 3
    assert LIVE_TOP_K == 50
    assert LIVE_HORIZON == 60


def _size_panel() -> pd.DataFrame:
    """因子 = 市值 + 偶数编号的独立信号；收益只跟信号走。"""
    rows: list[dict[str, object]] = []
    for m in range(4):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        for i in range(80):
            size = float(i)
            signal = 1.0 if i % 2 == 0 else 0.0
            rows.append(
                {
                    "date": day,
                    "symbol": f"S{i:02d}",
                    "fwd_ret": signal * 0.04,
                    "alpha": size * 10.0 + signal,
                    "small": float(80 - i),
                    "market_cap": size,
                    "liquidity": float(i),
                }
            )
    return pd.DataFrame(rows)


def test_neutralize_cross_section_strips_size() -> None:
    panel = neutralize_cross_section(_size_panel(), ["alpha"], ["market_cap"])
    for _, group in panel.groupby("date"):
        corr = np.corrcoef(group["alpha"].to_numpy(), group["market_cap"].to_numpy())[0, 1]
        assert abs(corr) < 0.15


def test_monthly_score_neutralize_prefers_signal_not_size() -> None:
    panel = _size_panel()
    raw = _monthly_score(panel, ["alpha"], {"alpha": 1.0}, neutralize=False)
    neut = _monthly_score(panel, ["alpha"], {"alpha": 1.0}, neutralize=True, risk_keys=["market_cap"])
    day = panel["date"].iloc[0]
    mask = panel["date"] == day
    raw_top = panel.loc[mask].assign(score=raw[mask]).sort_values("score", ascending=False).head(10)
    neut_top = panel.loc[mask].assign(score=neut[mask]).sort_values("score", ascending=False).head(10)
    raw_even = sum(1 for s in raw_top["symbol"] if int(s[1:]) % 2 == 0)
    neut_even = sum(1 for s in neut_top["symbol"] if int(s[1:]) % 2 == 0)
    assert raw_even <= 6
    assert neut_even >= 8


def test_liquidity_floor_excludes_thin_names() -> None:
    panel = _size_panel()
    result = monthly_rebalance(
        panel,
        ["small"],
        {"small": 1.0},
        top_k=10,
        fee=0.0,
        stamp=0.0,
        neutralize=False,
        liquidity_col="liquidity",
        liquidity_floor=0.2,
    )
    thin = {f"S{i:02d}" for i in range(16)}
    for row in result["monthly"]:
        assert set(row["top"]).isdisjoint(thin)


def test_monthly_rebalance_reports_index_excess() -> None:
    panel = _size_panel()
    dates = sorted(panel["date"].unique())
    index_fwd = {d: 0.01 for d in dates}
    result = monthly_rebalance(
        panel,
        ["alpha"],
        {"alpha": 1.0},
        top_k=10,
        fee=0.0,
        stamp=0.0,
        neutralize=False,
        index_fwd=index_fwd,
    )
    assert "excess_vs_index" in result["metrics"]
    assert result["metrics"]["index_annual"] is not None
    assert "index" in result["monthly"][0]
