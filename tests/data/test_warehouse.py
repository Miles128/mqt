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
