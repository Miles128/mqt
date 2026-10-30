"""可成交过滤 + 交易日前瞻收益。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.panel_builder import _compute_panel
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


def test_limit_up_threshold_follows_regime_change_dates() -> None:
    """涨跌幅是制度参数：创业板 2020-08-24 前 10%，920xxx 段 2021-11 前不按 30%。"""
    assert limit_up_threshold("300750", date="2018-06-29") == 0.10
    assert limit_up_threshold("300750", date="2020-08-21") == 0.10
    assert limit_up_threshold("300750", date="2020-08-24") == 0.20
    assert limit_up_threshold("300747", date=pd.Timestamp("2018-06-29")) == 0.10
    assert limit_up_threshold("920185", date="2018-06-29") == 0.10
    assert limit_up_threshold("920185", date="2022-01-04") == 0.30
    assert limit_up_threshold("688981", date="2019-08-01") == 0.20


def test_is_tradable_bar_drops_halt_and_limit_up() -> None:
    assert is_tradable_bar("600519", volume=1e6, change_pct=1.2) is True
    assert is_tradable_bar("600519", volume=0, change_pct=0.0) is False
    assert is_tradable_bar("600519", volume=1e6, change_pct=10.0) is False
    assert is_tradable_bar("300750", volume=1e6, change_pct=10.0) is True
    assert is_tradable_bar("hk00700", volume=1e6, change_pct=12.0) is True


def test_is_tradable_bar_applies_historical_limit() -> None:
    """创业板改革前 10% 封板必须不可成交（此前按 20% 阈值漏判）。"""
    assert (
        is_tradable_bar(
            "300747", volume=9e4, change_pct=9.99, close=17.94, high=17.94, date="2018-06-29"
        )
        is False
    )
    assert (
        is_tradable_bar(
            "300747", volume=9e4, change_pct=9.99, close=17.94, high=17.94, date="2021-06-29"
        )
        is True
    )


def test_limit_up_only_drops_when_sealed_at_high() -> None:
    """收盘封在当日最高才买不进；冲高回落（未封板）仍可成交。"""
    assert is_tradable_bar("600519", volume=1e6, change_pct=10.0, close=11.0, high=11.0) is False
    assert is_tradable_bar("600519", volume=1e6, change_pct=10.0, close=10.6, high=11.0) is True
    # qfq 收益含分红：除息日可能被放大到 10%，未封板则不该误杀
    assert is_tradable_bar("600519", volume=1e6, change_pct=10.4, close=9.0, high=9.2) is True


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


def _bars(n: int = 300, *, halt_last_month: bool = False, limit_up_last: bool = False) -> pd.DataFrame:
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
            # 真实库形态：sina 主源没有「涨跌幅」列 → 恒为 NULL
            "change_pct": np.full(n, np.nan),
        },
        index=days,
    )
    last_sec = _section_dates(df.index, "M")[-1]
    if halt_last_month:
        df.loc[last_sec, "volume"] = 0
    if limit_up_last:
        # 一字涨停：前收 ×1.10，四价合一（涨停判定读价格序列，不读 change_pct）
        sealed = float(df["close"].iloc[int(df.index.get_loc(last_sec)) - 1]) * 1.10
        df.loc[last_sec, ["open", "high", "low", "close"]] = sealed
    return df


def test_compute_panel_forward_is_horizon_trading_days() -> None:
    df = _bars()
    row = _compute_panel("000002", df, horizon=5, start="2024-01-02", freq="M")
    assert row is not None
    pairs = [(d, f) for d, f in zip(row.dates, row.forward_returns, strict=True) if f is not None]
    last, got = pairs[-1]
    idx = int(df.index.get_loc(pd.Timestamp(last)))
    expected = float(df["close"].iloc[idx + 5] / df["close"].iloc[idx] - 1)
    assert abs(got - expected) < 1e-9


def test_compute_panel_skips_sections_without_enough_history() -> None:
    """上市不足 120 根的截面不入池（此前只有整段 len(df) 校验，新股首日即入池）。"""
    from mqt.research.panel_builder import MIN_HISTORY_BARS

    df = _bars(n=330)
    row = _compute_panel("300747", df, horizon=5, start="2024-01-02", freq="M")
    assert row is not None
    first_pos = int(df.index.get_loc(pd.Timestamp(row.dates[0])))
    assert first_pos >= MIN_HISTORY_BARS - 1
    # 老股从第一个截面起就满足条件，序列更长
    assert len(row.dates) >= 6


def test_compute_panel_drops_halted_and_limit_up_section() -> None:
    halted = _compute_panel("000002", _bars(halt_last_month=True), 5, "2024-01-02", freq="M")
    limited = _compute_panel("000002", _bars(limit_up_last=True), 5, "2024-01-02", freq="M")
    clean = _compute_panel("000002", _bars(), 5, "2024-01-02", freq="M")
    assert clean is not None and halted is not None and limited is not None
    last_clean = clean.dates[-1]
    assert last_clean not in halted.dates
    assert last_clean not in limited.dates


def test_exec_day_flags_block_limit_up_open():
    from mqt.research.tradable import exec_day_flags

    # 主板：开盘 +10% → 不可买、可卖
    assert exec_day_flags("600000", open_=11.0, prev_close=10.0, volume=1e6) == (False, True)
    # 开盘 +9.9% → 可买（未触板）
    assert exec_day_flags("600000", open_=10.99, prev_close=10.0, volume=1e6) == (True, True)


def test_exec_day_flags_block_limit_down_open():
    from mqt.research.tradable import exec_day_flags

    assert exec_day_flags("600000", open_=9.0, prev_close=10.0, volume=1e6) == (True, False)


def test_exec_day_flags_volume_zero_blocked_both_sides():
    from mqt.research.tradable import exec_day_flags

    assert exec_day_flags("600000", open_=10.0, prev_close=10.0, volume=0) == (False, False)
    assert exec_day_flags("600000", open_=10.0, prev_close=10.0, volume=None) == (False, False)


def test_exec_day_flags_chinext_reform_date():
    from mqt.research.tradable import exec_day_flags

    # 2020-08-24 前创业板 10%，之后 20%
    assert exec_day_flags("300750", open_=11.0, prev_close=10.0, volume=1e6,
                          date="2020-01-05") == (False, True)
    assert exec_day_flags("300750", open_=11.0, prev_close=10.0, volume=1e6,
                          date="2021-01-05") == (True, True)


def test_exec_day_flags_hk_no_limit():
    from mqt.research.tradable import exec_day_flags

    assert exec_day_flags("hk00700", open_=110.0, prev_close=100.0, volume=1e6) == (True, True)
