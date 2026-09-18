"""因子面板持久化缓存：重复挖掘秒回 + 数据更新自动增量。

缓存粒度 = (参数指纹, symbol)：月末截面序列，float32 BLOB 存储。
**start-agnostic**：指纹不含 start，缓存始终按全局起点（DATA_START）计算
全量历史，读取时按请求 start 切片——同一因子集只存一份，避免"每个 start
各存一份"的重复膨胀（审计：#4 曾因此堆积 1.6GB / 11 个指纹）。
命中 = 参数一致 + 数据仓库未推进（universe.last_bar_date ≤ 缓存时值）；
过期 symbol 自动增量重算（qfq 复权更新亦随 last_bar_date 变化触发）。
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from mqt.config import DATA_START
from mqt.expressions.engine import FactorDef
from mqt.research.panel_builder import (
    _WORKERS,
    PanelRow,
    _compute_rows,
    _rows_to_frame,
)

# 面板构建语义版本：结构变化（如月截面完整性过滤）时递增，使旧缓存自动失效
_PANEL_VERSION = "v4"


def _params_fp(horizon: int, specs: list[str], extra: str = "") -> str:
    """参数指纹：specs 为 "因子key=渲染后表达式" 列表。

    表达式文本参与指纹 → 用户编辑自定义因子表达式后自动 miss 重算；
    extra 附加额外维度（如基本面列集合）。**不含 start**（start-agnostic）。
    """
    import hashlib

    canonical = f"{horizon}|{extra}|{','.join(sorted(specs))}"
    return hashlib.sha1(canonical.encode()).hexdigest()[:16]


def _slice_row(row: PanelRow, start: str) -> PanelRow:
    """按请求 start 截断（缓存存全量，读取时切片）。start 为空则原样返回。"""
    if not start:
        return row
    iso = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
    keep = [i for i, d in enumerate(row.dates) if d >= iso]
    if len(keep) == len(row.dates):
        return row
    return PanelRow(
        symbol=row.symbol,
        dates=[row.dates[i] for i in keep],
        factor_values={k: [v[i] for i in keep] for k, v in row.factor_values.items()},
        forward_returns=[row.forward_returns[i] for i in keep],
    )


def _fundamental_latest(
    session, symbols: list[str], fundamental_cols: tuple[str, ...]
) -> dict[str, object]:
    """每 symbol 的估值/财务最新日期（基本面料更新后缓存自动失效）。"""
    from sqlalchemy import func, select

    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS
    from mqt.db.models import Financial, ValuationBar

    if not fundamental_cols:
        return {}
    latest: dict[str, object] = {}
    if any(c in VALUATION_COLUMNS for c in fundamental_cols):
        rows = session.execute(
            select(ValuationBar.symbol, func.max(ValuationBar.date))
            .where(ValuationBar.symbol.in_(symbols))
            .group_by(ValuationBar.symbol)
        ).all()
        latest.update({r[0]: r[1] for r in rows})
    if any(c in FINANCIAL_COLUMNS for c in fundamental_cols):
        rows = session.execute(
            select(Financial.symbol, func.max(Financial.announce_date))
            .where(Financial.symbol.in_(symbols))
            .group_by(Financial.symbol)
        ).all()
        for sym, day in rows:
            current = latest.get(sym)
            if current is None or day > current:
                latest[sym] = day
    return latest


def _panel_row_pack(
    row: PanelRow, factor_keys: list[str]
) -> tuple[str, bytes, bytes]:
    """PanelRow → (dates_json, values_blob, forward_blob)。

    values_blob = float32 (m × k) 矩阵按行展平；缺失值 = NaN。
    """
    import json

    m = len(row.dates)
    k = len(factor_keys)
    vals = np.full((m, k), np.nan, dtype=np.float32)
    for j, key in enumerate(factor_keys):
        col = row.factor_values.get(key)
        if col:
            arr = np.asarray(col, dtype=np.float32)
            vals[:, j] = arr[:m]
    fwd = np.asarray(row.forward_returns, dtype=np.float32)
    return (
        json.dumps(row.dates, separators=(",", ":")),
        vals.tobytes(),
        fwd.tobytes(),
    )


def _panel_row_unpack(
    symbol: str,
    dates_json: str,
    values_blob: bytes,
    forward_blob: bytes,
    factor_keys: list[str],
) -> PanelRow:
    """缓存行 → PanelRow（因子列顺序与 factor_keys 对齐）。"""
    import json

    dates = json.loads(dates_json)
    m = len(dates)
    k = len(factor_keys)
    vals = np.frombuffer(values_blob, dtype=np.float32).reshape(m, k)
    fwd = np.frombuffer(forward_blob, dtype=np.float32)
    factor_values: dict[str, list[float | None]] = {}
    for j, key in enumerate(factor_keys):
        col = vals[:, j]
        factor_values[key] = [None if np.isnan(v) else float(v) for v in col]
    forward: list[float | None] = [None if np.isnan(v) else float(v) for v in fwd]
    return PanelRow(
        symbol=symbol,
        dates=dates,
        factor_values=factor_values,
        forward_returns=forward,
    )


def _cache_store(
    session: Session,
    rows: list[PanelRow],
    factor_keys: list[str],
    *,
    start: str,
    horizon: int,
    params_fp: str,
) -> None:
    """写缓存行（含 universe.last_bar_date 快照作为过期基准）。"""
    from sqlalchemy import select

    from mqt.db.models import FactorPanelCache, UniverseStock

    symbols = [r.symbol for r in rows]
    uni = {
        u.symbol: u.last_bar_date
        for u in session.scalars(
            select(UniverseStock).where(UniverseStock.symbol.in_(symbols))
        )
    }
    for row in rows:
        dates_json, values_blob, forward_blob = _panel_row_pack(row, factor_keys)
        entry = session.get(FactorPanelCache, (params_fp, row.symbol))
        if entry is None:
            entry = FactorPanelCache(params_fp=params_fp, symbol=row.symbol)
        entry.start = start
        entry.horizon = horizon
        entry.factor_keys_json = json.dumps(factor_keys, separators=(",", ":"))
        entry.dates_json = dates_json
        entry.values_blob = values_blob
        entry.forward_blob = forward_blob
        entry.max_bar_date = uni.get(row.symbol)
        session.add(entry)
    session.commit()


def build_panel_cached(
    symbols: list[str],
    factors: list[FactorDef],
    *,
    start: str = DATA_START,
    horizon: int = 20,
    max_stocks: int = 3000,
    workers: int = _WORKERS,
    refresh: bool = False,
    stats: dict[str, object] | None = None,
    fundamental_cols: tuple[str, ...] = (),
    freq: str = "M",
) -> pd.DataFrame | None:
    """缓存版面板构建：命中直接读库，过期/缺失增量重算。

    - 参数指纹 = (start, horizon, 因子表达式, 基本面列)：参数变化自动 miss；
    - 过期判定 = universe.last_bar_date 推进（数据仓库更新）；
      fundamental_cols 非空时额外检查估值/财务最新日期推进；
    - refresh=True 强制全量重算（qfq 重定价等场景）；
    - stats（可选 dict）回传缓存状态：hit/computed/params_fp/cached_at。
    """

    from sqlalchemy import select

    from mqt.db.models import FactorPanelCache, UniverseStock
    from mqt.db.session import SessionLocal

    if len(symbols) > max_stocks:
        symbols = symbols[:max_stocks]
    factor_keys = [f.key for f in factors]
    factor_specs = [f"{f.key}={f.render()}" for f in factors]
    params_fp = _params_fp(
        horizon, factor_specs,
        extra=_PANEL_VERSION
        + ("," + ",".join(fundamental_cols) if fundamental_cols else "")
        + ("" if freq == "M" else f",freq={freq}"),
    )
    # 缓存始终按全局起点计算全量历史，读取时按请求 start 切片（start-agnostic）
    compute_start = DATA_START

    session = SessionLocal()
    cached: dict[str, object] = {}  # 提前绑定：查询抛错时 stats 块不会 NameError
    rows: list[PanelRow] = []
    try:
        cached = {
            c.symbol: c
            for c in session.scalars(
                select(FactorPanelCache).where(
                    FactorPanelCache.params_fp == params_fp,
                    FactorPanelCache.symbol.in_(symbols),
                )
            )
        }
        if not refresh and cached:
            uni = {
                u.symbol: u.last_bar_date
                for u in session.scalars(
                    select(UniverseStock).where(UniverseStock.symbol.in_(symbols))
                )
            }
            fund_latest = _fundamental_latest(session, symbols, fundamental_cols)
            stale = [
                s
                for s in symbols
                if s not in cached
                or (
                    uni.get(s) is not None
                    and cached[s].max_bar_date is not None
                    and uni[s] > cached[s].max_bar_date
                )
                or (
                    fund_latest.get(s) is not None
                    and cached[s].max_bar_date is not None
                    and fund_latest[s] > cached[s].max_bar_date
                )
            ]
        else:
            stale = symbols
        if stale:
            rows = _compute_rows(
                stale, factors, start=compute_start, horizon=horizon, workers=workers,
                fundamental_cols=fundamental_cols, freq=freq,
            )
            _cache_store(
                session, rows, factor_keys,
                start=compute_start, horizon=horizon, params_fp=params_fp,
            )
        else:
            rows = []
        fresh = [
            _slice_row(
                _panel_row_unpack(
                    s,
                    cached[s].dates_json,
                    cached[s].values_blob,
                    cached[s].forward_blob,
                    factor_keys,
                ),
                start,
            )
            for s in symbols
            if s in cached and s not in stale
        ]
        # 新算的行按请求 start 切片后再返回
        rows = [_slice_row(r, start) for r in rows]
    finally:
        session.close()
    if stats is not None:
        stats["hit"] = len(fresh)
        stats["computed"] = len(rows)
        stats["params_fp"] = params_fp
        stats["cached_at"] = (
            max((c.computed_at.isoformat() for c in cached.values()), default=None)
            if cached
            else None
        )
    return _rows_to_frame([*fresh, *rows])


