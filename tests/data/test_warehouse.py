"""download_full_history 日期过滤单测（含修复回归：YYYYMMDD vs YYYY-MM-DD）。"""

from __future__ import annotations

from mqt.data.warehouse import _ymd_range


def test_ymd_range_converts_8digit_to_dashed() -> None:
    lo, hi = _ymd_range("20180101", "20260815")
    assert lo == "2018-01-01"
    assert hi == "2026-08-15"


def test_ymd_range_preserves_order_for_comparison() -> None:
    lo, hi = _ymd_range("20180101", "20260815")
    # 修复回归：8 位数字串与带连字符日期比较会错位（'-' < '0'）
    assert "2018-01-02" >= lo
    assert "2020-12-31" >= lo
    assert "2019-01-02" <= hi


def test_ymd_range_boundary() -> None:
    lo, hi = _ymd_range("20200101", "20200131")
    assert "2020-01-01" >= lo
    assert "2020-01-31" <= hi


def test_trading_days_includes_early_year(monkeypatch) -> None:
    # 回归：_trading_days 曾用 8 位 YYYYMMDD 与 str(date) 直接比较，
    # 导致 2018 交易日全被过滤（与 _ymd_range 同类 bug）。
    from datetime import date

    import pandas as pd

    from mqt.data import lhb as lhb_mod

    df = pd.DataFrame(
        {"trade_date": ["2017-12-29", "2018-01-02", "2018-12-28", "2019-01-02"]}
    )

    def fake_sina():
        return df

    monkeypatch.setattr(lhb_mod.ak, "tool_trade_date_hist_sina", fake_sina)
    days = lhb_mod._trading_days("20180101", "20181231")
    assert days == [date(2018, 1, 2), date(2018, 12, 28)]
