"""regime 组合回测单测（合成面板，不触库）。"""

from __future__ import annotations

import pandas as pd

from mqt.research.regime_combo import regime_combo, regime_labels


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
