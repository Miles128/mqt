"""研究用可成交判定：ST / 停牌 / 涨停。"""

from __future__ import annotations

from typing import Any

import pandas as pd

from mqt.data.markets import is_hk


def is_st_name(name: str) -> bool:
    compact = str(name or "").replace(" ", "").replace("　", "")
    upper = compact.upper()
    return upper.startswith(("*ST", "ST", "SST", "PT")) or compact.startswith("＊ST")


CHINEXT_REFORM_DATE = "2020-08-24"
"""创业板注册制改革日：此前涨跌幅 10%，此后 20%。"""

BSE_CODE_DATE = "2021-11-15"
"""920xxx 代码段启用日（北交所）：此前该段不适用 30% 涨跌幅。"""


def _iso_date(date: object) -> str | None:
    """日期入参统一成 ``YYYY-MM-DD``，便于与制度日期做字典序比较。"""
    if date is None:
        return None
    stamp = pd.Timestamp(date)
    return stamp.strftime("%Y-%m-%d")


def limit_up_threshold(symbol: str, *, date: object = None) -> float | None:
    """涨停幅度（小数）。港股无涨跌停，返回 None。

    涨跌幅是**随时间变化**的制度参数，不能只按代码段判定：创业板在
    2020-08-24 注册制改革前是 10%，之后才是 20%。只按代码段给 20% 会让
    改革前的封板日漏判，把一字涨停当成可成交截面（2026-10 审计发现：
    2018 年 300747/300748 以此途径进入持仓，吃到上市连板收益）。
    """
    if is_hk(symbol):
        return None
    stamp = _iso_date(date)
    if symbol.startswith(("300", "301")):
        if stamp is not None and stamp < CHINEXT_REFORM_DATE:
            return 0.10
        return 0.20
    if symbol.startswith(("688", "689")):
        return 0.20
    if symbol.startswith("92"):
        if stamp is not None and stamp < BSE_CODE_DATE:
            return 0.10
        return 0.30
    if symbol.startswith(("8", "4")):
        return 0.30
    return 0.10


def _change_as_fraction(change_pct: Any) -> float | None:
    """涨跌幅百分比 → 小数（10 → 0.10），与行情源的 change_pct 单位一致。"""
    if change_pct is None:
        return None
    try:
        value = float(change_pct)
    except (TypeError, ValueError):
        return None
    if value != value:
        return None
    return value / 100.0


def is_tradable_bar(
    symbol: str,
    *,
    volume: Any,
    change_pct: Any,
    close: Any = None,
    high: Any = None,
    date: object = None,
) -> bool:
    """截面日是否可成交：停牌/零成交剔除，收盘封涨停剔除。

    change_pct 由调用方从 qfq 相邻收盘推导（库内 bars.change_pct 恒为 NULL，
    直接读列会让这道护栏静默失效）。qfq 收益含分红，除息日可能被放大到涨停
    幅度，因此再加「收盘=当日最高」的封板条件：真涨停收盘价必然等于最高价，
    冲高回落（含被分红歪曲的假涨停）仍可成交，不该误杀。
    两者都缺省时保守按封板处理。
    """
    try:
        vol = float(volume)
    except (TypeError, ValueError):
        return False
    if vol != vol or vol <= 0:
        return False
    threshold = limit_up_threshold(symbol, date=date)
    if threshold is None:
        return True
    frac = _change_as_fraction(change_pct)
    if frac is None:
        return True
    if frac < threshold - 1e-4:
        return True
    if close is None or high is None:
        return False
    try:
        sealed = float(close) >= float(high) - 1e-9
    except (TypeError, ValueError):
        return False
    return not sealed


def exec_day_flags(
    symbol: str, *, open_: object, prev_close: object, volume: object, date: object = None
) -> tuple[bool, bool]:
    """执行日（信号次日开盘）可成交性 → (can_buy, can_sell)。

    开盘涨幅 ≥ 涨停阈值 → 不可买；开盘跌幅 ≥ 跌停阈值 → 不可卖；
    零成交/停牌 → 双边不可。阈值随板块与制度日期变化（limit_up_threshold）。
    港股无涨跌停，只查成交量。价格数据缺失时保守按不可成交处理。
    qfq 开盘/前收在除息日会失真，属已知近似（同 is_tradable_bar 的口径声明）。
    """
    try:
        vol = float(volume)
    except (TypeError, ValueError):
        return (False, False)
    if vol != vol or vol <= 0:
        return (False, False)
    threshold = limit_up_threshold(symbol, date=date)
    if threshold is None:
        return (True, True)
    try:
        op, pc = float(open_), float(prev_close)
    except (TypeError, ValueError):
        return (False, False)
    if pc <= 0:
        return (False, False)
    move = op / pc - 1.0
    return (move < threshold - 1e-4, move > -(threshold - 1e-4))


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
