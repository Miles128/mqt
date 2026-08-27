"""回测参数网格：两个数值参数，最多 10×10，返回夏普矩阵。"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from mqt.backtest.engine import run_backtest_on_df
from mqt.strategies import get_strategy


def numeric_scan_params(kind: str) -> list[str]:
    strategy = get_strategy(kind)
    keys = [p.key for p in strategy.params if p.type == "number"]
    if len(keys) < 2:
        raise ValueError(f"策略 {kind} 数值参数不足 2 个，无法做二维扫描")
    return keys[:2]


def _grid(param, n: int) -> list[float]:
    lo = float(param.min if param.min is not None else param.default)
    hi = float(param.max if param.max is not None else param.default)
    if hi <= lo:
        hi = lo + max(param.step or 1, 1)
    n = max(2, min(n, 10))
    raw = np.linspace(lo, hi, n)
    step = float(param.step or 1)
    if step >= 1:
        return sorted({float(int(round(v))) for v in raw})
    return [round(float(v), 4) for v in raw]


def scan_params(
    df: pd.DataFrame,
    kind: str,
    *,
    n: int = 10,
    fee: float = 0.0003,
    factors: list[Any] | None = None,
) -> dict[str, object]:
    strategy = get_strategy(kind)
    keys = numeric_scan_params(kind)
    by_key = {p.key: p for p in strategy.params}
    xs = _grid(by_key[keys[0]], n)
    ys = _grid(by_key[keys[1]], n)
    cells: list[dict[str, object]] = []
    grid: list[list[float | None]] = []
    for y in ys:
        row: list[float | None] = []
        for x in xs:
            params = strategy.merge_params({keys[0]: x, keys[1]: y})
            try:
                out = run_backtest_on_df(df, kind=kind, params=params, fee=fee, factors=factors)
                sharpe = out.metrics.get("sharpe")
                val = float(sharpe) if sharpe is not None and sharpe == sharpe else None
            except Exception:  # noqa: BLE001
                val = None
            row.append(val)
            cells.append({keys[0]: x, keys[1]: y, "sharpe": val})
        grid.append(row)
    return {
        "kind": kind,
        "x_key": keys[0],
        "y_key": keys[1],
        "x": xs,
        "y": ys,
        "grid": grid,
        "cells": cells,
        "n": len(xs) * len(ys),
    }
