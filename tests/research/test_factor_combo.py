"""因子组合回测单测（合成面板，不触库）。"""

from __future__ import annotations

import pandas as pd
import pytest

from mqt.research.factor_combo import combo_weights, monthly_rebalance, run_combo


def _panel() -> pd.DataFrame:
    """合成面板：6 只 × 4 期，fwd_ret 与因子 mom 严格正相关（强单调）。"""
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
                    "noise": 5.0 - float(i),  # 反向因子
                }
            )
    return pd.DataFrame(rows)


def test_combo_weights_normalize() -> None:
    report = [
        {"factor": "a", "ic_ir": 0.6},
        {"factor": "b", "ic_ir": -0.3},
        {"factor": "c", "ic_ir": 0.1},
    ]
    weights = combo_weights(report)
    assert abs(sum(abs(w) for w in weights.values()) - 1.0) < 1e-9
    assert weights["b"] < 0  # 负 ICIR 反向


def test_monthly_rebalance_picks_top() -> None:
    panel = _panel()
    result = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, top_k=2, fee=0.0, slippage=0.0, stamp=0.0
    )
    # 每月选 mom 最高的 2 只（S5/S6），月度收益 = (0.05+0.06)/2 = 0.055
    for row in result["monthly"]:
        assert set(row["top"]) == {"S5", "S6"}
        assert abs(row["combo"] - 0.055) < 1e-6
    # 净值累计 = 1.055^4
    assert abs(result["equity"][-1]["value"] - 1.055**4) < 1e-3
    # 首月换手 1，其后 0
    assert result["monthly"][0]["turnover"] == 1.0
    assert result["monthly"][1]["turnover"] == 0.0


def test_monthly_rebalance_detail_breakdown() -> None:
    panel = _panel()
    result = monthly_rebalance(
        panel, ["mom"], {"mom": 1.0}, top_k=2, fee=0.0, slippage=0.0, stamp=0.0
    )
    detail = result["monthly"][-1]["detail"]
    assert set(detail) == {"S5", "S6"}
    row = detail["S6"]
    # 单因子：算法分 = 截面百分位 × 权重 × 100（S6 的 mom 全截面最高 → 100）
    assert abs(row["score"] - 100.0) < 1e-6
    assert abs(row["factors"][0]["contribution"] - row["score"]) < 1e-6
    assert row["factors"][0]["factor"] == "mom"


def test_score_breakdown_contributions_sum_to_score() -> None:
    from mqt.research.factor_combo import score_breakdown

    panel = _panel()
    weights = {"mom": 0.7, "noise": -0.3}
    detail = score_breakdown(panel, ["mom", "noise"], weights, ["S6"])
    row = detail["S6"]
    total = sum(item["contribution"] for item in row["factors"])
    assert abs(total - row["score"]) < 0.1  # 明细贡献之和 = 算法分（含舍入）
    assert len(row["factors"]) == 2


def test_monthly_rebalance_rejects_missing_column() -> None:
    with pytest.raises(ValueError, match="缺少因子列"):
        monthly_rebalance(_panel(), ["nope"], {"nope": 1.0})


def test_run_combo_full_flow() -> None:
    panel = _panel()
    report = [
        {"factor": "mom", "ic_ir": 0.5},
        {"factor": "noise", "ic_ir": -0.5},
    ]
    result = run_combo(panel, ["mom", "noise"], report, top_k=2)
    assert "weights" in result
    assert result["months"] == 4
    assert abs(result["weights"]["noise"] + 0.5) < 1e-9  # 反向权重为负
