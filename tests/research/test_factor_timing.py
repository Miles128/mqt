"""因子级择时组合单测（合成面板，不触库）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.factor_timing import _rolling_weights, factor_timing, ic_matrix


def _panel(seed: int = 7) -> pd.DataFrame:
    """18 期 × 120 只：factor_a 后 9 期与 fwd 正相关，factor_b 前 9 期正相关。"""
    rng = np.random.default_rng(seed)
    rows: list[dict[str, object]] = []
    for m in range(18):
        day = pd.Timestamp("2023-06-30") + pd.DateOffset(months=m)
        a = rng.normal(size=120)
        b = rng.normal(size=120)
        signal = (a if m >= 9 else 0.0) + (b if m < 9 else 0.0)
        for i in range(120):
            rows.append(
                {
                    "date": day,
                    "label_end": day + pd.offsets.BDay(5),
                    "symbol": f"S{i}",
                    "fwd_ret": signal[i] * 0.02 + rng.normal(scale=0.01),
                    "a": a[i],
                    "b": b[i],
                }
            )
    return pd.DataFrame(rows)


def test_ic_matrix_shape_and_range() -> None:
    panel = _panel()
    ic = ic_matrix(panel, ["a", "b"])
    assert list(ic.columns) == ["a", "b"]
    assert len(ic) == 18
    assert ic.abs().max().max() <= 1.0 + 1e-9


def test_rolling_weights_activate_only_relevant() -> None:
    ic = ic_matrix(_panel(), ["a", "b"])
    weights = _rolling_weights(ic, window=6, min_abs_ic=0.1)
    assert len(weights) == 18 - 6
    # 前段只启用 b（a 前段无信号），后段只启用 a（b 后段无信号）
    early = weights[1]  # 窗口 6..11 期：b 活跃
    late = weights[-2]  # 窗口末段：a 活跃
    assert "b" in early and "a" not in early
    assert "a" in late and "b" not in late


def test_factor_timing_oos_uses_trailing_only() -> None:
    panel = _panel()
    # 窗口 6、无前瞻：每期权重由过去 6 期滚动 IC 决定
    result = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, top_k=20, fee=0.0, slippage=0.0
    )
    assert result["months"] == 18 - 6
    assert 0 <= result["metrics"]["excess_annual"] <= 1.0  # 信号真实 → 样本内为正
    assert result["monthly"][0]["active_factors"]  # 首期应启用某因子


def test_factor_timing_train_frac_returns_oos() -> None:
    panel = _panel()
    result = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, top_k=20,
        fee=0.0, slippage=0.0, train_frac=0.6,
    )
    from mqt.api.responses import ComboResult

    ComboResult.model_validate(result)
    assert "out_of_sample" in result
    assert result["out_of_sample"]["months"] == (18 - 6) - int((18 - 6) * 0.6)
    assert "factor_usage" in result["out_of_sample"]


def test_factor_timing_inactive_month_is_neutral() -> None:
    # 两因子均为噪声（与 fwd 无关）→ 滚动 |IC| 低于阈值 → 启用 0 因子 → 中性
    rng = np.random.default_rng(3)
    rows = []
    for m in range(14):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        x = rng.normal(size=80)
        y = rng.normal(size=80)
        for i in range(80):
            rows.append(
                {"date": day,
                    "label_end": day + pd.offsets.BDay(5), "symbol": f"S{i}", "fwd_ret": rng.normal(scale=0.02), "x": x[i], "y": y[i]}
            )
    panel = pd.DataFrame(rows)
    result = factor_timing(
        panel, ["x", "y"], window=6, min_abs_ic=0.05, top_k=10, fee=0.0, slippage=0.0
    )
    # 噪声因子：多数月份无信号启用
    assert result["inactive_months"] >= result["months"] // 2
    for row in result["monthly"]:
        if not row["active_factors"]:
            assert row["combo"] == row["benchmark"]  # 中性立场 = 基准


def test_factor_timing_icir_and_vote_modes() -> None:
    panel = _panel()
    base = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, top_k=20, fee=0.0, slippage=0.0
    )
    icir = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, mode="icir",
        top_k=20, fee=0.0, slippage=0.0,
    )
    vote = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, vote=True,
        top_k=20, fee=0.0, slippage=0.0,
    )
    # 三种模式都应有正样本内超额（合成信号真实）且不抛错
    for r in (base, icir, vote):
        assert r["metrics"]["excess_annual"] > 0
    # 投票是子集：启用因子数 ≤ 基准
    base_active = max(len(row["active_factors"]) for row in base["monthly"])
    vote_active = max(len(row["active_factors"]) for row in vote["monthly"])
    assert vote_active <= base_active


def test_factor_timing_hold_months_cuts_turnover() -> None:
    panel = _panel()
    monthly = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, top_k=20, fee=0.0, hold_months=1
    )
    quarterly = factor_timing(
        panel, ["a", "b"], window=6, min_abs_ic=0.1, top_k=20, fee=0.0, hold_months=3
    )
    assert quarterly["metrics"]["avg_turnover"] < monthly["metrics"]["avg_turnover"]
    held_months = sum(1 for row in quarterly["monthly"] if row["turnover"] == 0.0)
    assert held_months >= quarterly["months"] // 2


def test_factor_timing_exposes_last_window_ic() -> None:
    result = factor_timing(
        _panel(), ["a", "b"], window=6, min_abs_ic=0.1, top_k=20, fee=0.0
    )
    assert set(result["last_window_ic"]) == {"a", "b"}
    assert abs(result["last_window_ic"]["a"]) <= 1.0 + 1e-9

def test_factor_timing_charges_square_root_impact() -> None:
    """全票同波动、同成交额 → 冲击增量可手算，与当期选中了谁无关。"""
    import math

    panel = _panel()
    panel["vol20"] = 0.4
    panel["liquidity"] = 2.0
    common = {
        "window": 6, "min_abs_ic": 0.1, "top_k": 20,
        "fee": 0.0, "slippage": 0.0, "stamp": 0.0,
        "neutralize": False, "liquidity_col": None,
    }
    free = factor_timing(panel, ["a", "b"], **common)  # type: ignore[arg-type]
    paid = factor_timing(panel, ["a", "b"], account_size=1e6, impact_k=0.5, **common)  # type: ignore[arg-type]
    side = 0.5 * (0.4 / math.sqrt(252.0)) * math.sqrt((1e6 / 20) / 2e8)
    for f, p in zip(free["monthly"], paid["monthly"], strict=True):
        # 换手 t 的冲击 = t × 2 × 单边率；换手 0 的月份必须分文不扣
        assert abs((f["combo"] - p["combo"]) - f["turnover"] * 2 * side) < 1e-6
