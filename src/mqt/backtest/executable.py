"""执行约束原语：信号顺延与整手股数。

可成交性判定（涨跌停/停牌）在 research.tradable.exec_day_flags；
本模块只做信号层处理，纯函数、无 I/O。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _defer_one(mask: np.ndarray, can: np.ndarray, max_wait: int) -> np.ndarray:
    """单类信号顺延：mask 为 True 的 bar 若不可成交，挂单保留至下一可成交 bar。

    挂单期间出现新信号则旧挂单作废（新信号重新计时）——单标的全进全出
    场景下挂单期间不会有同向新信号，此近似不改变结果。
    """
    result = np.zeros(len(mask), dtype=bool)
    waiting = 0
    for i in range(len(mask)):
        if waiting and can[i]:
            result[i] = True
            waiting = 0
            continue
        if waiting:
            waiting += 1
            if waiting > max_wait:
                waiting = 0
            continue
        if mask[i]:
            if can[i]:
                result[i] = True
            else:
                waiting = 1
    return result


def defer_signals(
    entries: pd.Series,
    exits: pd.Series,
    can_buy: pd.Series,
    can_sell: pd.Series,
    *,
    max_wait: int = 3,
) -> tuple[pd.Series, pd.Series]:
    """entry 落在不可买日顺延至下一 can_buy 日（最多 max_wait 天，过期丢弃）；exit 同理。

    输入输出均与传入 Series 同索引、同长度。T+1 由日频 shift(1) 天然保证，
    本函数不额外处理。
    """
    e = _defer_one(entries.to_numpy(dtype=bool), can_buy.to_numpy(dtype=bool), max_wait)
    x = _defer_one(exits.to_numpy(dtype=bool), can_sell.to_numpy(dtype=bool), max_wait)
    return pd.Series(e, index=entries.index), pd.Series(x, index=exits.index)


def lot_share_counts(equity: pd.Series, open_price: pd.Series, lot: int = 100) -> pd.Series:
    """逐 bar 可买整手股数：floor(前一 bar 权益 / 开盘价 / lot) * lot。

    首日无前 bar，用首行权益（对应回测初始资金）。权益口径为前收盘盯市，
    与「信号次日开盘成交」的资金可用口径一致。
    """
    prev_equity = equity.shift(1)
    prev_equity.iloc[0] = equity.iloc[0]
    affordable = (prev_equity / open_price.replace(0, np.nan)).fillna(0.0)
    return (affordable // lot * lot).astype(int)
