"""研究内核一致性测试：4 套 IC/权重实现必须口径一致（重构安全网）。

背景：项目里同一"截面 Spearman IC"曾有三份独立实现（ic_report /
factor_timing / factor_refine），权重也有两份（combo_weights /
_rolling_weights）。本文件锁定它们的**数值一致性**——重构前后都必须通过，
从而保证收敛过程不改变任何历史结论的口径。

（factor_analysis 的时序 IC 是单标的滚动窗口，属不同域，不在此列。）
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.expressions.engine import FactorDef

_N_DATES = 8
_N_STOCKS = 120


@pytest.fixture(scope="module")
def panel() -> pd.DataFrame:
    """合成面板：factor_a 与 fwd_ret 正相关、factor_b 负相关（IC 可复现）。"""
    rng = np.random.default_rng(7)
    rows = []
    for d in range(_N_DATES):
        day = pd.Timestamp("2021-01-31") + pd.DateOffset(months=d)
        base = rng.normal(size=_N_STOCKS)
        noise = rng.normal(scale=0.3, size=_N_STOCKS)
        for i in range(_N_STOCKS):
            rows.append(
                {
                    "date": day,
                    "symbol": f"S{i:03d}",
                    "factor_a": base[i],
                    "factor_b": -base[i] + noise[i],
                    "fwd_ret": 0.02 * base[i] + rng.normal(scale=0.01),
                }
            )
    return pd.DataFrame(rows)


def _fdefs() -> list[FactorDef]:
    return [
        FactorDef(key="factor_a", name="a", expression="x"),
        FactorDef(key="factor_b", name="b", expression="x"),
    ]


# ── IC 口径一致性 ──────────────────────────────────────────


def test_ic_matrix_matches_report_series(panel: pd.DataFrame) -> None:
    """② factor_timing.ic_matrix 与 ① ic_report 的逐期 IC 必须逐值相等。"""
    from mqt.research.factor_timing import ic_matrix
    from mqt.research.ic_report import cross_sectional_ic_report

    matrix = ic_matrix(panel, ["factor_a", "factor_b"])
    report = cross_sectional_ic_report(panel, _fdefs(), min_abs_ic=0.0)
    by_key = {r["factor"]: r for r in report}
    for key in ["factor_a", "factor_b"]:
        col = matrix[key].dropna()
        r = by_key[key]
        assert r["samples"] == len(col)
        assert r["ic_mean"] == pytest.approx(round(float(col.mean()), 4), abs=1e-4)
        std = float(col.std(ddof=1))
        expected_ir = round(float(col.mean()) / std, 4) if std > 0 else 0.0
        assert r["ic_ir"] == pytest.approx(expected_ir, abs=1e-4)


def test_ic_matrix_matches_factor_ic_series(panel: pd.DataFrame) -> None:
    """③ factor_refine.factor_ic_series 与 ② ic_matrix 必须逐值相等。"""
    from mqt.research.factor_refine import factor_ic_series
    from mqt.research.factor_timing import ic_matrix

    matrix = ic_matrix(panel, ["factor_a", "factor_b"])
    series = factor_ic_series(panel, ["factor_a", "factor_b"])
    for key in ["factor_a", "factor_b"]:
        np.testing.assert_allclose(series[key], matrix[key].dropna().to_numpy(), rtol=1e-12)


def test_ic_signs_follow_construction(panel: pd.DataFrame) -> None:
    """构造成立性检查：factor_a 正 IC、factor_b 负 IC。"""
    from mqt.research.factor_timing import ic_matrix

    matrix = ic_matrix(panel, ["factor_a", "factor_b"])
    assert matrix["factor_a"].mean() > 0.4
    assert matrix["factor_b"].mean() < -0.2


# ── 权重口径一致性 ────────────────────────────────────────


def test_combo_weights_is_icir_normalised(panel: pd.DataFrame) -> None:
    """combo_weights = 各因子 ic_ir / Σ|ic_ir|（含符号）。"""
    from mqt.research.factor_combo import combo_weights
    from mqt.research.ic_report import cross_sectional_ic_report

    report = cross_sectional_ic_report(panel, _fdefs(), min_abs_ic=0.0)
    weights = combo_weights(report)
    total = sum(abs(r["ic_ir"]) for r in report)
    for r in report:
        assert weights[r["factor"]] == pytest.approx(r["ic_ir"] / total, abs=1e-12)
    assert sum(weights.values()) == pytest.approx(sum(r["ic_ir"] for r in report) / total, abs=1e-9)


def test_rolling_weights_equals_window_icir(panel: pd.DataFrame) -> None:
    """_rolling_weights 的每期权重 = 该窗口 IC 的 ICIR 归一化（|IC| 达标才启用）。"""
    from mqt.research.factor_timing import _rolling_weights, ic_matrix

    ic = ic_matrix(panel, ["factor_a", "factor_b"])
    window, min_abs = 3, 0.05
    periods = _rolling_weights(ic, window, min_abs)
    assert len(periods) == len(ic) - window
    for i, weights in enumerate(periods):
        win = ic.iloc[i : i + window]
        expected: dict[str, float] = {}
        for key in ic.columns:
            valid = win[key].dropna()
            if len(valid) < max(4, window // 3):
                continue
            mean_ic = float(valid.mean())
            std_ic = float(valid.std(ddof=1))
            if abs(mean_ic) < min_abs or std_ic <= 0:
                continue
            expected[key] = mean_ic / std_ic
        total = sum(abs(v) for v in expected.values())
        if total > 0:
            expected = {k: v / total for k, v in expected.items()}
        assert set(weights) == set(expected)
        for k in expected:
            assert weights[k] == pytest.approx(expected[k], abs=1e-12)
