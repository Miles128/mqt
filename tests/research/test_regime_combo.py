"""regime 组合回测单测（合成面板，不触库）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.research.regime_combo import (
    regime_combo,
    regime_combo3,
    regime_labels,
    regime_labels3,
)


def _panel() -> pd.DataFrame:
    """6 期 × 100 只：牛市因子 bull 与 fwd 正相关，熊市因子 bear 与 fwd 负相关。"""
    import numpy as np

    rng = np.random.default_rng(11)
    rows: list[dict[str, object]] = []
    for m in range(6):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=m)
        b = rng.normal(size=100)
        for i in range(100):
            rows.append(
                {
                    "date": day,
                    "symbol": f"S{i}",
                    "fwd_ret": (b[i] if m >= 3 else -b[i]) * 0.02,
                    "bull": b[i],
                    "bear": b[i],
                }
            )
    return pd.DataFrame(rows)


def test_regime_labels_bull_bear() -> None:
    dates = pd.bdate_range("2024-01-01", periods=400)
    close = pd.Series([100.0] * 200 + list(range(201, 401)), index=dates)
    bench = pd.DataFrame({"date": dates, "close": close})
    regime = regime_labels(bench, ma_window=50)
    assert regime.iloc[10] == 0  # 早期横盘：非牛市
    assert regime.iloc[-10] == 1  # 后期持续上涨：牛市


def test_regime_combo_switches_weight_sets() -> None:

    panel = _panel()
    dates = pd.to_datetime(panel["date"].unique())
    regime = pd.Series(
        [0, 0, 0, 1, 1, 1], index=dates, dtype=int
    )
    result = regime_combo(
        panel,
        bull_keys=["bull"],
        bear_keys=["bear"],
        bull_weights={"bull": 1.0},
        bear_weights={"bear": -1.0},
        regime=regime,
        top_k=10,
        fee=0.0,
        slippage=0.0,
    )
    from mqt.api.responses import ComboResult

    ComboResult.model_validate(result)
    assert result["regime_counts"] == {"bull": 3, "bear": 3}
    # 熊市期 bear 权重 -1 → 选 bear 最低（fwd 最高）✓；牛市期 bull 权重 +1 → 选最高 ✓
    # 两期都应选出正收益组（fwd 由构造保证）→ 所有月度收益 > 0
    for row in result["monthly"]:
        assert row["combo"] > 0, row
    assert row["regime"] in ("bull", "bear")  # noqa: B023
    # 首月全换仓；因子随机 → 换手为正
    assert result["monthly"][0]["turnover"] == 1.0
    assert result["metrics"]["avg_turnover"] > 0


def test_regime_combo_missing_regime_skipped() -> None:
    panel = _panel()
    dates = pd.to_datetime(panel["date"].unique())
    regime = pd.Series([0, 0, 1, 1], index=dates[:4], dtype=int)  # 缺后 2 期
    result = regime_combo(
        panel,
        bull_keys=["bull"],
        bear_keys=["bear"],
        bull_weights={"bull": 1.0},
        bear_weights={"bear": -1.0},
        regime=regime,
        top_k=10,
        fee=0.0,
        slippage=0.0,
    )
    assert result["months"] == 4
    assert result["skipped_months"] == 2


def test_regime_labels3_states_and_confirmation() -> None:
    # 强趋势：先熊后牛；MA 附近剧烈穿越 → chop 并滞后确认
    dates = pd.bdate_range("2024-01-01", periods=600)
    close = [100.0] * 300 + [100 + i * 0.5 for i in range(300)]
    bench = pd.DataFrame({"date": dates, "close": close})
    r = regime_labels3(bench, ma_window=50, band_pct=0.01, confirm_days=3)
    assert r.iloc[0] == "chop"  # 前段横盘震荡
    assert r.iloc[-1] == "bull"  # 后段持续上涨
    # 滞后确认：状态串长度 ≥ confirm_days（无 <3 日的孤立状态）
    vals = r.tolist()
    runs = []
    cur, n = vals[0], 1
    for v in vals[1:]:
        if v == cur:
            n += 1
        else:
            runs.append(n)
            cur, n = v, 1
    runs.append(n)
    assert min(runs) >= 3


def test_regime_combo3_switches_three_sets() -> None:
    panel = _panel()
    dates = pd.to_datetime(panel["date"].unique())
    regime = pd.Series(["bear", "chop", "chop", "bull", "bull", "bull"], index=dates)
    result = regime_combo3(
        panel,
        bull_keys=["bull"],
        chop_keys=["bull"],
        bear_keys=["bear"],
        bull_weights={"bull": 1.0},
        chop_weights={"bull": 0.5},
        bear_weights={"bear": -1.0},
        regime=regime,
        top_k=10,
        fee=0.0,
        slippage=0.0,
    )
    assert result["regime_counts"] == {"bull": 3, "chop": 2, "bear": 1}
    states = {row["regime"] for row in result["monthly"]}
    assert states == {"bull", "chop", "bear"}


def test_regime_combo_charges_impact_and_stamp() -> None:
    """regime 组合此前漏收卖出印花税；接入 turnover_cost 后应与 combo 同口径。"""
    import math

    from mqt.research.costs import STAMP_DUTY_A

    panel = _panel()
    panel["vol20"] = 0.4
    panel["liquidity"] = 2.0
    dates = pd.to_datetime(panel["date"].unique())
    common = {
        "bull_keys": ["bull"], "bear_keys": ["bear"],
        "bull_weights": {"bull": 1.0}, "bear_weights": {"bear": -1.0},
        "regime": pd.Series([1] * 6, index=dates, dtype=int),
        "top_k": 10, "fee": 0.0, "slippage": 0.0,
    }
    no_stamp = regime_combo(panel, stamp=0.0, **common)  # type: ignore[arg-type]
    stamp_only = regime_combo(panel, **common)  # type: ignore[arg-type]
    paid = regime_combo(panel, account_size=1e6, impact_k=0.5, stamp=0.0, **common)  # type: ignore[arg-type]
    side = 0.5 * (0.4 / math.sqrt(252.0)) * math.sqrt((1e6 / 10) / 2e8)
    for bare, taxed, impacted in zip(
        no_stamp["monthly"], stamp_only["monthly"], paid["monthly"], strict=True
    ):
        t = bare["turnover"]
        assert abs((bare["combo"] - taxed["combo"]) - t * STAMP_DUTY_A) < 1e-6
        assert abs((bare["combo"] - impacted["combo"]) - t * 2 * side) < 1e-6




@pytest.mark.parametrize("three_state", [False, True])
def test_index_is_aligned_and_partial_coverage_never_becomes_zero(three_state):
    from mqt.research.kernels import monthly_grid_metrics

    panel = _panel()
    dates = pd.to_datetime(panel["date"].unique())
    index = dict(zip(dates, [0.0, 0.02, 0.03, 0.01, 0.0, -0.01], strict=True))
    common = {"bull_keys": ["bull"], "bear_keys": ["bear"],
              "bull_weights": {"bull": 1.0}, "bear_weights": {"bear": -1.0},
              "top_k": 10}
    if three_state:
        run = regime_combo3
        common.update(chop_keys=["bull"], chop_weights={"bull": 1.0})
        regimes = pd.Series(["bull"] * len(dates), index=dates)
    else:
        run = regime_combo
        regimes = pd.Series([1] * len(dates), index=dates)
    result = run(panel, **common, regime=regimes, index_fwd=index)
    expected = (np.prod(1 + np.array(list(index.values()))) ** (12 / len(dates))) - 1
    assert result["monthly"][0]["index"] == 0
    assert result["metrics"]["index_annual"] == pytest.approx(expected, abs=1e-4)
    assert result["metrics"]["index_coverage"] == 1
    assert monthly_grid_metrics(result["monthly"])["index_annual"] == result["metrics"]["index_annual"]
    del index[dates[2]]
    partial = run(panel, **common, regime=regimes, index_fwd=index)
    assert partial["metrics"]["index_annual"] is None
    assert partial["metrics"]["excess_vs_index"] is None
    assert partial["metrics"]["index_coverage"] == pytest.approx(5 / 6)
    assert monthly_grid_metrics(partial["monthly"])["excess_vs_index"] is None


def test_regime_combo3_event_mode_holds_between_confirmed_flips() -> None:
    panel = _panel().assign(chop=lambda d: d["bull"])
    dates = pd.to_datetime(panel["date"].unique())
    regime = pd.Series(["chop", "chop", "bull", "bull", "bull", "bear"], index=dates, dtype=object)
    result = regime_combo3(
        panel,
        bull_keys=["bull"],
        chop_keys=["chop"],
        bear_keys=["bear"],
        bull_weights={"bull": 1.0},
        chop_weights={"chop": 1.0},
        bear_weights={"bear": -1.0},
        regime=regime,
        top_k=10,
        fee=0.0,
        slippage=0.0,
        rebalance_mode="event",
        confirm_periods=2,
    )
    assert result["rebalance_mode"] == "event"
    # 首期建仓；牛市连续 2 期确认后换一次；熊市只出现 1 期不确认
    assert result["rebalance_count"] == 2
    assert result["months"] == 6
    assert sum(1 for row in result["monthly"] if row["turnover"] == 0) >= 3
