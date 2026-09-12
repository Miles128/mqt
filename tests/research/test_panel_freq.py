"""截面频率：月末 vs 周末最后交易日。"""

from __future__ import annotations

import pandas as pd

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
    monthly = _params_fp("20150101", 5, specs, extra=_PANEL_VERSION)
    weekly = _params_fp("20150101", 5, specs, extra=_PANEL_VERSION + ",freq=W")
    assert monthly != weekly
