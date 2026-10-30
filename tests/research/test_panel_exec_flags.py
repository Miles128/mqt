"""面板执行日可成交标志测试。"""

from __future__ import annotations

import pandas as pd

from mqt.research.panel_builder import MIN_HISTORY_BARS, _compute_panel


def _monthly_frame(n: int = MIN_HISTORY_BARS + 200) -> pd.DataFrame:
    """n 根横盘（10 元）日线；历史门槛之后仍有 ≥6 个月末截面。"""
    idx = pd.bdate_range("2022-01-03", periods=n)
    return pd.DataFrame(
        {
            "open": [10.0] * n,
            "high": [10.1] * n,
            "low": [9.9] * n,
            "close": [10.0] * n,
            "volume": [1e6] * n,
        },
        index=idx,
    )


def _last_section_and_next(df: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
    from mqt.research.panel_builder import _section_dates

    section = _section_dates(df.index, "M")
    ts = section[-1]
    pos = int(df.index.get_loc(ts))
    return ts, df.index[pos + 1]


def test_compute_panel_carries_exec_flags() -> None:
    df = _monthly_frame()
    ts, nxt = _last_section_and_next(df)
    # 执行日开盘 +10%（相对前收 10.0）→ 涨停不可买
    df.loc[nxt, "open"] = 11.0
    row = _compute_panel("600000", df, horizon=1)
    assert row is not None
    assert row.exec_buy_ok is not None and row.exec_sell_ok is not None
    assert len(row.exec_buy_ok) == len(row.dates)
    assert row.exec_buy_ok[-1] is False
    assert row.exec_sell_ok[-1] is True


def test_compute_panel_exec_flags_tradable_day() -> None:
    df = _monthly_frame()
    row = _compute_panel("600000", df, horizon=1)
    assert row is not None
    assert row.exec_buy_ok[-1] is True
    assert row.exec_sell_ok[-1] is True


def test_rows_to_frame_includes_exec_columns() -> None:
    from mqt.research.panel_builder import _rows_to_frame

    df = _monthly_frame()
    row = _compute_panel("600000", df, horizon=1)
    frame = _rows_to_frame([row], freq="M")
    assert frame is not None
    assert "exec_buy_ok" in frame.columns
    assert "exec_sell_ok" in frame.columns
