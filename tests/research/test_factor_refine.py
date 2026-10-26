"""因子精炼单测：相关性去重 + 假因子校准（合成面板）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.factor_refine import (
    calibrated_threshold,
    cluster_factors,
    noise_ic_distribution,
    refine_factors,
)


def _panel() -> pd.DataFrame:
    """6 期 × 200 只：fwd 与 A 强正相关、B=A 复制（高度相关）、C 噪声。"""
    rng = np.random.default_rng(7)
    rows: list[dict[str, object]] = []
    for m in range(6):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        a = rng.normal(size=200)
        for i in range(200):
            rows.append(
                {
                    "date": day,
                    "label_end": day + pd.offsets.BDay(5),
                    "symbol": f"S{i}",
                    "fwd_ret": a[i] * 0.02 + rng.normal(scale=0.001),
                    "A": a[i],
                    "B": a[i],  # 与 A 完全相关
                    "C": rng.normal(size=1)[0],
                }
            )
    return pd.DataFrame(rows)


def test_cluster_factors_dedup() -> None:
    clusters = cluster_factors(_panel(), ["A", "B", "C"], corr_threshold=0.7)
    factors = [c["factor"] for c in clusters]
    assert "C" in factors
    # A/B 完全相关 → 只保留一个（ICIR 更高者）
    assert len({f for f in factors if f in ("A", "B")}) == 1
    # 簇成员包含另一个
    ab_cluster = next(c for c in clusters if c["factor"] in ("A", "B"))
    assert set(ab_cluster["members"]) == {"A", "B"}


def test_noise_distribution_and_threshold() -> None:
    noise = noise_ic_distribution(_panel(), n_factors=20, seed=42)
    # 每个假因子一个时间均值（不是逐期 IC 拼接）
    assert 0 < len(noise) <= 20
    thr = calibrated_threshold(noise, quantile=0.95)
    assert 0.0 < thr < 1.0
    # 纯噪声 |IC| 95 分位应明显小于强因子 |IC|
    assert thr < 0.5


def test_refine_factors_flow() -> None:
    from mqt.expressions.engine import FactorDef

    panel = _panel()
    factors = [
        FactorDef(key="A", name="a", expression="x"),
        FactorDef(key="B", name="b", expression="x"),
        FactorDef(key="C", name="c", expression="x"),
    ]
    result = refine_factors(panel, factors, min_abs_ic=0.0)
    from mqt.api.responses import RefineResult

    RefineResult.model_validate(result)
    assert result["independent_count"] <= 3
    assert "noise_ic_quantiles" in result
    assert result["passed_count"] >= 1


def test_split_panel_time_order() -> None:
    from mqt.research.factor_refine import split_panel

    train, test = split_panel(_panel(), train_frac=0.5)
    assert train["date"].max() < test["date"].min()
    assert len(train) + len(test) == len(_panel())


def test_orthogonalize_reduces_explained_ic() -> None:
    from mqt.research.factor_refine import orthogonalize_ic_report

    # A = 风险因子 R + 小噪声：正交后 IC 显著低于正交前
    rng = np.random.default_rng(3)
    rows = []
    for m in range(6):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        r = rng.normal(size=200)
        for i in range(200):
            rows.append(
                {
                    "date": day,
                    "label_end": day + pd.offsets.BDay(5),
                    "symbol": f"S{i}",
                    "fwd_ret": r[i] * 0.02 + rng.normal(scale=0.001),
                    "A": r[i] + rng.normal(scale=0.1),
                    "R": r[i],
                }
            )
    panel = pd.DataFrame(rows)
    result = orthogonalize_ic_report(panel, ["A"], ["R"])
    row = result["report"][0]
    assert row["factor"] == "A"
    assert abs(row["ic_mean"]) > 0.5  # 正交前强相关
    assert abs(row["ortho_ic_mean"]) < 0.3  # 正交后残差与收益关系大幅减弱


def _style_break_panel() -> pd.DataFrame:
    """24 期 × 120 只：alive 全程有效；stale 仅前 12 期有效、后 12 期噪声。"""
    rng = np.random.default_rng(11)
    rows: list[dict[str, object]] = []
    for m in range(24):
        day = pd.Timestamp("2023-01-31") + pd.DateOffset(months=m)
        alive = rng.normal(size=120)
        stale = rng.normal(size=120)
        signal = alive * 0.8 + (stale * 0.8 if m < 12 else 0.0)
        for i in range(120):
            rows.append(
                {
                    "date": day,
                    "label_end": day + pd.offsets.BDay(5),
                    "symbol": f"S{i}",
                    "fwd_ret": signal[i] * 0.03 + rng.normal(scale=0.005),
                    "alive": alive[i],
                    "stale": stale[i],
                }
            )
    return pd.DataFrame(rows)


def test_recency_gate_marks_style_break() -> None:
    from mqt.research.factor_refine import recency_gate

    gate = recency_gate(_style_break_panel(), ["alive", "stale"], threshold=0.04, recent_periods=12)
    assert gate["alive"]["full_pass"] is True
    assert gate["alive"]["recent_pass"] is True
    assert gate["alive"]["stale"] is False
    assert gate["stale"]["full_pass"] is True
    assert gate["stale"]["recent_pass"] is False
    assert gate["stale"]["stale"] is True


def test_recency_gate_insufficient_history_does_not_kill() -> None:
    from mqt.research.factor_refine import recency_gate

    gate = recency_gate(_panel(), ["A"], threshold=0.02, recent_periods=12)
    assert gate["A"]["insufficient"] is True
    assert gate["A"]["recent_pass"] is True
    assert gate["A"]["stale"] is False


def test_refine_factors_drops_stale_when_required() -> None:
    from mqt.expressions.engine import FactorDef

    panel = _style_break_panel()
    factors = [
        FactorDef(key="alive", name="alive", expression="x"),
        FactorDef(key="stale", name="stale", expression="x"),
    ]
    dropped = refine_factors(panel, factors, min_abs_ic=0.0, require_recent=True, recent_periods=12)
    dropped_keys = {c["factor"] for c in dropped["clusters"]}
    dropped_members = dropped_keys | {m for c in dropped["clusters"] for m in c["members"]}
    assert "alive" in dropped_keys
    assert "stale" not in dropped_members
    assert dropped["stale_count"] >= 1
    kept = refine_factors(panel, factors, min_abs_ic=0.0, require_recent=False, recent_periods=12)
    kept_members = {c["factor"] for c in kept["clusters"]} | {
        m for c in kept["clusters"] for m in c["members"]
    }
    assert {"alive", "stale"} <= kept_members
