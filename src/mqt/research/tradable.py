"""研究用可成交判定：ST / 停牌 / 涨停。"""

from __future__ import annotations

from typing import Any

import pandas as pd

from mqt.data.markets import is_hk


def is_st_name(name: str) -> bool:
    compact = str(name or "").replace(" ", "").replace("　", "")
    upper = compact.upper()
    return upper.startswith(("*ST", "ST", "SST", "PT")) or compact.startswith("＊ST")


def limit_up_threshold(symbol: str) -> float | None:
    """涨停幅度（小数）。港股无涨跌停，返回 None。"""
    if is_hk(symbol):
        return None
    if symbol.startswith(("300", "301", "688", "689")):
        return 0.20
    if symbol.startswith(("8", "4")) or symbol.startswith("92"):
        return 0.30
    return 0.10


def _change_as_fraction(change_pct: Any) -> float | None:
    """bars.change_pct 与行情源一致，单位是百分比（10 = 涨停 10%）。"""
    if change_pct is None:
        return None
    try:
        value = float(change_pct)
    except (TypeError, ValueError):
        return None
    if value != value:
        return None
    return value / 100.0


def is_tradable_bar(symbol: str, *, volume: Any, change_pct: Any) -> bool:
    try:
        vol = float(volume)
    except (TypeError, ValueError):
        return False
    if vol != vol or vol <= 0:
        return False
    threshold = limit_up_threshold(symbol)
    if threshold is None:
        return True
    frac = _change_as_fraction(change_pct)
    if frac is None:
        return True
    return frac < threshold - 1e-4


def stride_sample(items: list[str], n: int) -> list[str]:
    """等距抽样，覆盖代码空间两端（避免 000xxx 前缀截断）。"""
    if len(items) <= n:
        return items
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def trading_day_forward(close: pd.Series, ts: pd.Timestamp, horizon: int) -> float | None:
    """沿交易日索引 +horizon，不用自然日近似。"""
    if ts not in close.index:
        return None
    idx = close.index.get_loc(ts)
    if not isinstance(idx, (int, float)):
        return None
    future = int(idx) + int(horizon)
    if future >= len(close):
        return None
    cur = float(close.iloc[int(idx)])
    fut = float(close.iloc[future])
    if cur <= 0:
        return None
    return fut / cur - 1.0
