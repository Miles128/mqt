"""市场标识：A 股与港股代码隔离。

港股内部代码 = hk + 5 位数字（如腾讯 hk00700），避免与 A 股 000xxx 撞号。
"""

from __future__ import annotations

HK_PREFIX = "hk"
Market = str  # "A" | "HK"


def is_hk(symbol: str) -> bool:
    return symbol.startswith(HK_PREFIX) and symbol[len(HK_PREFIX) :].isdigit()


def market_of(symbol: str) -> Market:
    return "HK" if is_hk(symbol) else "A"


def to_internal(code: str) -> str:
    """港股展示代码 / 已规范化代码 → 内部 symbol。"""
    raw = str(code).strip().lower().replace(".hk", "")
    if not raw:
        raise ValueError("港股代码为空")
    if raw.startswith(HK_PREFIX):
        raw = raw[len(HK_PREFIX) :]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        raise ValueError(f"无效港股代码: {code}")
    return f"{HK_PREFIX}{digits.zfill(5)}"


def to_vendor(symbol: str) -> str:
    """内部 symbol → 数据源代码（00700）。"""
    if not is_hk(symbol):
        raise ValueError(f"非港股内部代码: {symbol}")
    return symbol[len(HK_PREFIX) :]
