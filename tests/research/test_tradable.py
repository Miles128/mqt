"""可成交过滤 + 交易日前瞻收益。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.panel_builder import FACTOR_PANEL_LIST, _compute_panel
from mqt.research.tradable import (
    is_st_name,
    is_tradable_bar,
    limit_up_threshold,
    trading_day_forward,
)


def test_is_st_name_catches_common_prefixes() -> None:
    assert is_st_name("ST中华")
    assert is_st_name("*ST海航")
    assert is_st_name("＊ST海航")
    assert is_st_name("SST集琦")
    assert is_st_name("PT水仙")
    assert not is_st_name("贵州茅台")
    assert not is_st_name("腾讯控股")


def test_limit_up_threshold_by_board() -> None:
    assert limit_up_threshold("600519") == 0.10
    assert limit_up_threshold("000001") == 0.10
    assert limit_up_threshold("300750") == 0.20
    assert limit_up_threshold("688981") == 0.20
    assert limit_up_threshold("830799") == 0.30
    assert limit_up_threshold("hk00700") is None


def test_is_tradable_bar_drops_halt_and_limit_up() -> None:
    assert is_tradable_bar("600519", volume=1e6, change_pct=1.2) is True
    assert is_tradable_bar("600519", volume=0, change_pct=0.0) is False
    assert is_tradable_bar("600519", volume=1e6, change_pct=10.0) is False
    assert is_tradable_bar("300750", volume=1e6, change_pct=10.0) is True
    assert is_tradable_bar("hk00700", volume=1e6, change_pct=12.0) is True


def test_trading_day_forward_uses_index_offset_not_calendar() -> None:
    days = pd.bdate_range("2024-01-29", periods=12)  # Mon ...
    close = pd.Series(np.arange(10.0, 22.0), index=days)
    ts = pd.Timestamp("2024-01-31")  # Wed
    # 交易日 +5：2/1, 2/2, 2/5, 2/6, 2/7
    got = trading_day_forward(close, ts, 5)
    expected = float(close.loc["2024-02-07"] / close.loc["2024-01-31"] - 1)
    assert abs(got - expected) < 1e-12
    # 自然日 ×2 会落到 2/10，必须区分开
    calendar = float(close.loc["2024-02-09"] / close.loc["2024-01-31"] - 1)
    assert abs(got - calendar) > 1e-9


def _bars(n: int = 160, *, halt_last_month: bool = False, limit_up_last: bool = False) -> pd.DataFrame:
    from mqt.research.panel_builder import _section_dates

    days = pd.bdate_range("2024-01-02", periods=n)
    close = np.linspace(10.0, 20.0, n)
    df = pd.DataFrame(
        {
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": np.full(n, 1e6),
            "change_pct": np.full(n, 0.5),
        },
        index=days,
    )
    last_sec = _section_dates(df.index, "M")[-1]
    if halt_last_month:
        df.loc[last_sec, "volume"] = 0
    if limit_up_last:
        df.loc[last_sec, "change_pct"] = 10.0
    return df


def test_compute_panel_forward_is_horizon_trading_days() -> None:
    FACTOR_PANEL_LIST.clear()
    df = _bars()
    row = _compute_panel("000002", df, horizon=5, start="2024-01-02", freq="M")
    assert row is not None
    last = pd.Timestamp(row.dates[-1])
    idx = int(df.index.get_loc(last))
    expected = float(df["close"].iloc[idx + 5] / df["close"].iloc[idx] - 1)
    assert abs(row.forward_returns[-1] - expected) < 1e-9


def test_compute_panel_drops_halted_and_limit_up_section() -> None:
    FACTOR_PANEL_LIST.clear()
    halted = _compute_panel("000002", _bars(halt_last_month=True), 5, "2024-01-02", freq="M")
    limited = _compute_panel("000002", _bars(limit_up_last=True), 5, "2024-01-02", freq="M")
    clean = _compute_panel("000002", _bars(), 5, "2024-01-02", freq="M")
    assert clean is not None and halted is not None and limited is not None
    last_clean = clean.dates[-1]
    assert last_clean not in halted.dates
    assert last_clean not in limited.dates
