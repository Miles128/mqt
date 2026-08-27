"""截面扫描：最新一期截面上按 2–3 个条件过滤。"""

from __future__ import annotations

from typing import Any

import pandas as pd

_OPS = frozenset({"gt", "lt", "top_n", "bottom_n"})


def screen_snapshot(
    panel: pd.DataFrame,
    conditions: list[dict[str, Any]],
    *,
    as_of: str | None = None,
) -> pd.DataFrame:
    """在单期截面上依次应用条件。conditions 最多 3 条。"""
    if panel.empty:
        raise ValueError("截面为空")
    if not conditions:
        raise ValueError("至少一条筛选条件")
    if len(conditions) > 3:
        raise ValueError("最多 3 条筛选条件")

    work = panel.copy()
    if "date" not in work.columns or "symbol" not in work.columns:
        raise ValueError("面板缺少 date/symbol")
    work["date"] = work["date"].astype(str).str.slice(0, 10)
    day = as_of or str(work["date"].max())
    snap = work[work["date"] == day].copy()
    if snap.empty:
        raise ValueError(f"截面日期 {day} 无数据")

    for cond in conditions:
        key = str(cond.get("key") or "")
        op = str(cond.get("op") or "")
        if key not in snap.columns:
            raise ValueError(f"截面缺少列: {key}")
        if op not in _OPS:
            raise ValueError(f"未知算子: {op}")
        series = pd.to_numeric(snap[key], errors="coerce")
        snap = snap.assign(**{key: series}).dropna(subset=[key])
        if op == "gt":
            snap = snap[snap[key] > float(cond["value"])]
        elif op == "lt":
            snap = snap[snap[key] < float(cond["value"])]
        elif op == "top_n":
            n = int(cond.get("n") or 0)
            if n < 1:
                raise ValueError("top_n 需要 n≥1")
            snap = snap.nlargest(n, key)
        else:
            n = int(cond.get("n") or 0)
            if n < 1:
                raise ValueError("bottom_n 需要 n≥1")
            snap = snap.nsmallest(n, key)
        if snap.empty:
            break
    snap = snap.reset_index(drop=True)
    snap.attrs["as_of"] = day
    return snap
