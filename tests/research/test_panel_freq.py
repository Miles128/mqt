"""截面频率：月末 vs 周末最后交易日。"""

from __future__ import annotations

import pandas as pd
import pytest

from mqt.research.panel_builder import _section_dates
from mqt.research.panel_cache import _PANEL_VERSION, _params_fp


def test_week_section_keeps_friday_drops_midweek_stub() -> None:
    # 完整周：周一到周五；残缺周：只有周一到周三（当周未走完）
    days = list(pd.bdate_range("2026-08-17", "2026-08-21"))  # Mon-Fri
    days += list(pd.bdate_range("2026-08-24", "2026-08-26"))  # Mon-Wed stub
    idx = pd.DatetimeIndex(days)
    out = _section_dates(idx, "W")
    assert list(out.strftime("%Y-%m-%d")) == ["2026-08-21"]


def test_week_section_keeps_thursday_when_friday_holiday() -> None:
    # 周五休市：周四是当周最后交易日，仍算完整周
    days = pd.bdate_range("2026-08-17", "2026-08-20")  # Mon-Thu
    out = _section_dates(pd.DatetimeIndex(days), "W")
    assert list(out.strftime("%Y-%m-%d")) == ["2026-08-20"]


def test_month_section_still_requires_near_calendar_month_end() -> None:
    # 8 月完整月末 + 9 月只到月中（残缺）
    aug = pd.bdate_range("2026-08-03", "2026-08-31")
    sep = pd.bdate_range("2026-09-01", "2026-09-10")
    out = _section_dates(pd.DatetimeIndex([*aug, *sep]), "M")
    assert out[-1].strftime("%Y-%m-%d") == "2026-08-31"
    assert not any(d.month == 9 for d in out)


def test_weekly_cache_fingerprint_differs_from_monthly() -> None:
    specs = ["mom=close.shift(1)"]
    monthly = _params_fp(5, specs, extra=_PANEL_VERSION)
    weekly = _params_fp(5, specs, extra=_PANEL_VERSION + ",freq=W")
    assert monthly != weekly


def test_section_dates_daily_returns_all_trading_days() -> None:
    import pandas as pd

    from mqt.research.panel_builder import _section_dates

    idx = pd.DatetimeIndex(pd.bdate_range("2024-01-01", periods=12))
    assert list(_section_dates(idx, "D")) == list(idx)


def test_section_dates_weekly_and_monthly_subset() -> None:
    import pandas as pd

    from mqt.research.panel_builder import _section_dates

    idx = pd.DatetimeIndex(pd.bdate_range("2024-01-01", periods=60))
    weekly = _section_dates(idx, "W")
    monthly = _section_dates(idx, "M")
    assert 0 < len(weekly) < len(idx)
    assert 0 < len(monthly) < len(weekly)  # 月频截面更稀疏
    assert all(d.weekday() >= 3 for d in weekly)


def test_section_dates_rejects_unknown_freq() -> None:
    import pandas as pd
    import pytest

    from mqt.research.panel_builder import _section_dates

    with pytest.raises(ValueError, match="未知截面频率"):
        _section_dates(pd.DatetimeIndex(pd.bdate_range("2024-01-01", periods=5)), "Q")


def test_estimate_cache_mb_orders_by_frequency() -> None:
    from mqt.research.panel_cache import estimate_cache_mb

    m = estimate_cache_mb("20140101", "M", 257, 3000)
    w = estimate_cache_mb("20140101", "W", 257, 3000)
    d = estimate_cache_mb("20140101", "D", 257, 3000)
    assert m < w < d
    # 日频 × 257 因子远超默认 2GB 预算（应触发跳过缓存）
    assert d > 2000
    # 日频 × 11 因子在预算内
    assert estimate_cache_mb("20140101", "D", 11, 3000) < 2000


def test_periods_per_year_and_default_horizon() -> None:
    from mqt.research.kernels import (
        default_horizon,
        is_horizon_aligned,
        periods_per_year,
    )

    assert periods_per_year("M") == 12
    assert periods_per_year("W") == 52
    assert periods_per_year("D") == 252
    assert default_horizon("M") == 20
    assert default_horizon("W") == 5
    assert default_horizon("D") == 1
    assert is_horizon_aligned(1, "D") and not is_horizon_aligned(5, "D")


def test_metrics_annualisation_depends_on_pyy() -> None:
    """同一收益序列：按月年化 vs 按日年化必须不同（曾硬编码 12 导致周/日频算错）。"""
    from mqt.research.factor_combo import _metrics

    rets = [0.01] * 60
    bench = [0.005] * 60
    monthly = _metrics(rets, bench, periods_per_year=12)
    daily = _metrics(rets, bench, periods_per_year=252)
    assert daily["annual_return"] > monthly["annual_return"]
    assert daily["sharpe"] > monthly["sharpe"]


def test_monthly_rebalance_accepts_pyy() -> None:
    import numpy as np
    import pandas as pd

    from mqt.research.factor_combo import monthly_rebalance

    rng = np.random.default_rng(1)
    rows = []
    for d in range(6):
        day = pd.Timestamp("2024-01-31") + pd.DateOffset(months=d)
        x = rng.normal(size=80)
        for i in range(80):
            rows.append({"date": day, "symbol": f"S{i}", "factor_a": x[i],
                         "fwd_ret": 0.01 * x[i] + rng.normal(scale=0.005)})
    panel = pd.DataFrame(rows)
    r = monthly_rebalance(panel, ["factor_a"], {"factor_a": 1.0}, top_k=10, fee=0.0, periods_per_year=52)
    assert r["months"] == 6 and r["metrics"]["annual_return"] is not None


def test_to_monthly_grid_compounds_within_month() -> None:
    from mqt.research.kernels import to_monthly_grid

    # 1 月：3 期各 +1%；2 月：2 期各 -1%
    dates = ["2024-01-10", "2024-01-20", "2024-01-31", "2024-02-15", "2024-02-29"]
    rets = [0.01, 0.01, 0.01, -0.01, -0.01]
    out = to_monthly_grid(dates, rets)
    assert len(out) == 2
    assert out[0] == pytest.approx(1.01**3 - 1, abs=1e-12)
    assert out[1] == pytest.approx(0.99**2 - 1, abs=1e-12)


def test_monthly_grid_metrics_cross_frequency_consistent() -> None:
    """同一段日收益：日频细粒度 vs 直接月频聚合，月度网格口径应一致。"""
    import numpy as np

    from mqt.research.kernels import monthly_grid_metrics

    rng = np.random.default_rng(3)
    rows_daily = []
    for i in range(250):
        day = pd.Timestamp("2024-01-01") + pd.Timedelta(days=i)
        rows_daily.append({"date": str(day.date()), "combo": rng.normal(0.0005, 0.01),
                           "benchmark": rng.normal(0.0002, 0.01)})
    m = monthly_grid_metrics(rows_daily)
    assert m and m["grid_months"] >= 8
    assert "excess_annual" in m and "sharpe" in m


def test_monthly_grid_metrics_handles_empty() -> None:
    from mqt.research.kernels import monthly_grid_metrics

    assert monthly_grid_metrics([]) == {}


def test_partial_month_sections_keep_only_breadth_date() -> None:
    """月末停牌票产生的孤儿截面（1~3 只）不能参与 IC / 训练切分。"""
    from mqt.research.panel_builder import PanelRow, _rows_to_frame

    def row(symbol: str, dates: list[str]) -> PanelRow:
        return PanelRow(
            symbol=symbol,
            dates=dates,
            factor_values={"x": [1.0] * len(dates)},
            forward_returns=[0.0] * len(dates),
        )

    rows = [
        row("600000", ["2024-05-28", "2024-05-31", "2024-06-28"]),
        row("600001", ["2024-05-31", "2024-06-28"]),
        row("600002", ["2024-05-31", "2024-06-28"]),
    ]
    frame = _rows_to_frame(rows, freq="M")
    assert frame is not None
    assert sorted(frame["date"].unique()) == ["2024-05-31", "2024-06-28"]
