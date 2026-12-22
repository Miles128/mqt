"""因子面板持久化缓存：重复挖掘秒回 + 数据更新自动增量。

缓存粒度 = (参数指纹, symbol)：月末截面序列，float64 BLOB 存储。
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
# v5：涨停判定改由 qfq 相邻收盘推导（bars.change_pct 恒为 NULL，读列等于没过滤）
#     → v4 及更早的面板把封死的一字板日当成可成交截面，必须重算。
# v6：携带真实标签结束交易日，训练和定权不得读未到期收益。
# v7：保留计算精度，首次计算/缓存命中/部分重算使用相同数值及股票行序。
# v8：涨停阈值按制度日期判定（创业板 2020-08-24 前 10%）+ 截面日历史不足
#     120 根的票不入池（此前新股上市首日就进截面，吃满连板收益）。
# v9：截面行携带执行日（下一交易日开盘）可成交标志 exec_buy_ok/exec_sell_ok，
#     供组合调仓模拟涨停买不进/跌停卖不出。
# v10：执行日可成交标志真正落缓存（v9 只计算未持久化，缓存命中后组合链拿不到）。
_PANEL_VERSION = "v10"


def _params_fp(horizon: int, specs: list[str], extra: str = "") -> str:
    """参数指纹：specs 为 "因子key=渲染后表达式" 列表。

    表达式文本参与指纹 → 用户编辑自定义因子表达式后自动 miss 重算；
    extra 附加额外维度（如基本面列集合）。**不含 start**（start-agnostic）。
    """
    import hashlib

    canonical = f"{horizon}|{extra}|{','.join(sorted(specs))}"
    return hashlib.sha1(canonical.encode()).hexdigest()[:16]


def estimate_cache_mb(start: str, freq: str, n_factors: int, n_symbols: int) -> float:
    """粗估缓存体积（MB）：截面数 × (因子数+收益列) × float64 × 股票数。

    截面数按年均频率推算（D≈242 / W≈50 / M≈11），用于决定是否值得缓存。
    """
    from datetime import date as _date

    years = max(0.1, (_date.today() - _date(int(start[:4]), int(start[4:6]), int(start[6:8]))).days / 365)
    per_year = {"D": 242.0, "W": 50.0, "M": 11.0}.get(freq, 11.0)
    sections = years * per_year
    return sections * (n_factors + 1) * 8.0 * n_symbols / 1e6


def _slice_values(values: list | np.ndarray, keep: list[int]):
    if isinstance(values, np.ndarray):
        return values[np.asarray(keep, dtype=np.intp)]
    return [values[i] for i in keep]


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
        factor_values={k: _slice_values(v, keep) for k, v in row.factor_values.items()},
        forward_returns=_slice_values(row.forward_returns, keep),
        label_ends=[row.label_ends[i] for i in keep] if row.label_ends is not None else None,
        exec_buy_ok=(
            [row.exec_buy_ok[i] for i in keep] if row.exec_buy_ok is not None else None
        ),
        exec_sell_ok=(
            [row.exec_sell_ok[i] for i in keep] if row.exec_sell_ok is not None else None
        ),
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

    values_blob = float64 (m × k) 矩阵按行展平；缺失值 = NaN。
    """
    import json

    m = len(row.dates)
    k = len(factor_keys)
    if k:
        cols: list[np.ndarray] = []
        for key in factor_keys:
            col = row.factor_values.get(key)
            if col is None:
                cols.append(np.full(m, np.nan))
                continue
            arr = col if isinstance(col, np.ndarray) else np.asarray(col, dtype=np.float64)
            arr = arr.astype(np.float64, copy=False)
            if len(arr) < m:
                padded = np.full(m, np.nan)
                padded[: len(arr)] = arr
                arr = padded
            cols.append(arr[:m])
        vals = np.column_stack(cols)
    else:
        vals = np.empty((m, 0), dtype=np.float64)
    fwd = (
        row.forward_returns.astype(np.float64, copy=False)
        if isinstance(row.forward_returns, np.ndarray)
        else np.asarray(row.forward_returns, dtype=np.float64)
    )
    meta: dict[str, object] = {
        "dates": row.dates,
        "label_ends": row.label_ends,
        "dtype": "float64",
    }
    if row.exec_buy_ok is not None:
        meta["exec_buy_ok"] = list(row.exec_buy_ok)
    if row.exec_sell_ok is not None:
        meta["exec_sell_ok"] = list(row.exec_sell_ok)
    return (
        json.dumps(meta, separators=(",", ":")),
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

    payload = json.loads(dates_json)
    dates = payload["dates"] if isinstance(payload, dict) else payload
    label_ends = payload.get("label_ends") if isinstance(payload, dict) else None
    m = len(dates)
    k = len(factor_keys)
    dtype = payload.get("dtype", "float32") if isinstance(payload, dict) else "float32"
    if dtype not in ("float32", "float64"):
        raise ValueError(f"未知面板缓存数值类型: {dtype}")
    vals = np.frombuffer(values_blob, dtype=dtype).reshape(m, k)
    fwd = np.frombuffer(forward_blob, dtype=dtype)
    factor_values: dict[str, list[float | None]] = {}
    for j, key in enumerate(factor_keys):
        col = vals[:, j]
        factor_values[key] = [None if np.isnan(v) else float(v) for v in col]
    forward: list[float | None] = [None if np.isnan(v) else float(v) for v in fwd]
    exec_buy_ok = payload.get("exec_buy_ok") if isinstance(payload, dict) else None
    exec_sell_ok = payload.get("exec_sell_ok") if isinstance(payload, dict) else None
    return PanelRow(
        symbol=symbol,
        dates=dates,
        factor_values=factor_values,
        forward_returns=forward,
        label_ends=label_ends,
        exec_buy_ok=exec_buy_ok,
        exec_sell_ok=exec_sell_ok,
    )


def _panel_row_unpack_arrays(
    symbol: str,
    dates_json: str,
    values_blob: bytes,
    forward_blob: bytes,
    factor_keys: list[str],
    start: str | None = None,
) -> PanelRow:
    """缓存行 → ndarray-backed PanelRow（广表组装快路径，不逐元素转 Python float）。"""
    import json

    payload = json.loads(dates_json)
    dates = payload["dates"] if isinstance(payload, dict) else payload
    label_ends = payload.get("label_ends") if isinstance(payload, dict) else None
    exec_buy_ok = payload.get("exec_buy_ok") if isinstance(payload, dict) else None
    exec_sell_ok = payload.get("exec_sell_ok") if isinstance(payload, dict) else None
    m = len(dates)
    k = len(factor_keys)
    dtype = payload.get("dtype", "float32") if isinstance(payload, dict) else "float32"
    if dtype not in ("float32", "float64"):
        raise ValueError(f"未知面板缓存数值类型: {dtype}")
    vals = np.frombuffer(values_blob, dtype=dtype).reshape(m, k)
    fwd = np.frombuffer(forward_blob, dtype=dtype)
    if start:
        iso = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
        keep = [i for i, d in enumerate(dates) if d >= iso]
        if len(keep) != m:
            idx = np.asarray(keep, dtype=np.intp)
            dates = [dates[i] for i in keep]
            label_ends = [label_ends[i] for i in keep] if label_ends is not None else None
            exec_buy_ok = (
                [exec_buy_ok[i] for i in keep] if exec_buy_ok is not None else None
            )
            exec_sell_ok = (
                [exec_sell_ok[i] for i in keep] if exec_sell_ok is not None else None
            )
            vals = vals[idx]
            fwd = fwd[idx]
    if vals.dtype != np.float64:
        vals = vals.astype(np.float64)
        fwd = fwd.astype(np.float64)
    factor_values = {key: vals[:, j] for j, key in enumerate(factor_keys)}
    return PanelRow(
        symbol=symbol,
        dates=dates,
        factor_values=factor_values,
        forward_returns=fwd,
        label_ends=label_ends,
        exec_buy_ok=exec_buy_ok,
        exec_sell_ok=exec_sell_ok,
    )


def _cache_store(
    cache_session: Session,
    main_session: Session,
    rows: list[PanelRow],
    factor_keys: list[str],
    *,
    start: str,
    horizon: int,
    params_fp: str,
) -> None:
    """写缓存行到缓存库（含 universe.last_bar_date 快照作为过期基准）。

    max_bar_date 来自主库 universe 表，rows 写缓存会话（独立缓存库）。
    """
    from sqlalchemy import select

    from mqt.db.models import FactorPanelCache, UniverseStock

    symbols = [r.symbol for r in rows]
    uni = {
        u.symbol: u.last_bar_date
        for u in main_session.scalars(
            select(UniverseStock).where(UniverseStock.symbol.in_(symbols))
        )
    }
    existing = {
        c.symbol: c
        for c in cache_session.scalars(
            select(FactorPanelCache).where(
                FactorPanelCache.params_fp == params_fp,
                FactorPanelCache.symbol.in_(symbols),
            )
        )
    }
    for row in rows:
        dates_json, values_blob, forward_blob = _panel_row_pack(row, factor_keys)
        entry = existing.get(row.symbol)
        if entry is None:
            entry = FactorPanelCache(params_fp=params_fp, symbol=row.symbol)
        entry.start = start
        entry.horizon = horizon
        entry.factor_keys_json = json.dumps(factor_keys, separators=(",", ":"))
        entry.dates_json = dates_json
        entry.values_blob = values_blob
        entry.forward_blob = forward_blob
        entry.max_bar_date = uni.get(row.symbol)
        cache_session.add(entry)
    cache_session.commit()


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

    from mqt.db.cache import get_cache_session
    from mqt.db.models import FactorPanelCache, UniverseStock, WarehouseRevision
    from mqt.db.session import SessionLocal

    if len(symbols) > max_stocks:
        symbols = symbols[:max_stocks]

    with SessionLocal() as revision_session:
        revision = revision_session.get(WarehouseRevision, "bars")
        revision_token = revision.token if revision else "legacy"
    factor_keys = [f.key for f in factors]
    factor_specs = [f"{f.key}={f.render()}" for f in factors]
    params_fp = _params_fp(
        horizon, factor_specs,
        extra=_PANEL_VERSION + ",bars=" + revision_token
        + ("," + ",".join(fundamental_cols) if fundamental_cols else "")
        + ("" if freq == "M" else f",freq={freq}"),
    )
    # 缓存始终按全局起点计算全量历史，读取时按请求 start 切片（start-agnostic）
    compute_start = DATA_START

    # 规模护栏：高截面频率 × 多因子面板可达数 GB，超预算则跳过缓存（直接计算）
    from mqt.config import panel_cache_budget_mb

    est_mb = estimate_cache_mb(compute_start, freq, len(factor_keys), len(symbols))
    budget_mb = panel_cache_budget_mb()
    if est_mb > budget_mb:
        # 超预算不落缓存：只算请求窗口，别为一次日频请求把 12 年历史全跑一遍。
        rows_nc = _compute_rows(
            symbols, factors, start=start or compute_start, horizon=horizon, workers=workers,
            fundamental_cols=fundamental_cols, freq=freq,
        )
        by_symbol_nc = {r.symbol: _slice_row(r, start) for r in rows_nc}
        rows_nc = [by_symbol_nc[s] for s in symbols if s in by_symbol_nc]
        if stats is not None:
            stats.update({
                "hit": 0, "computed": len(rows_nc), "params_fp": params_fp,
                "cached_at": None,
                "cache_skipped": f"预估 {est_mb:.0f}MB > 预算 {budget_mb}MB（freq={freq}）",
            })
        return _rows_to_frame(rows_nc, freq=freq)

    # 主库（universe / 基本面快照）与缓存库（面板行）分开两个会话
    main_session = SessionLocal()
    cache_session = get_cache_session()
    cached: dict[str, object] = {}  # 提前绑定：查询抛错时 stats 块不会 NameError
    rows: list[PanelRow] = []
    try:
        cached = {
            c.symbol: c
            for c in cache_session.scalars(
                select(FactorPanelCache).where(
                    FactorPanelCache.params_fp == params_fp,
                    FactorPanelCache.symbol.in_(symbols),
                )
            )
        }
        if not refresh and cached:
            uni = {
                u.symbol: u.last_bar_date
                for u in main_session.scalars(
                    select(UniverseStock).where(UniverseStock.symbol.in_(symbols))
                )
            }
            fund_latest = _fundamental_latest(main_session, symbols, fundamental_cols)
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
                cache_session, main_session, rows, factor_keys,
                start=compute_start, horizon=horizon, params_fp=params_fp,
            )
        else:
            rows = []
        fresh = [
            _panel_row_unpack_arrays(
                s,
                cached[s].dates_json,
                cached[s].values_blob,
                cached[s].forward_blob,
                factor_keys,
                start=start,
            )
            for s in symbols
            if s in cached and s not in stale
        ]
        # 新算的行按请求 start 切片后再返回
        rows = [_slice_row(r, start) for r in rows]
    finally:
        cache_session.close()
        main_session.close()
    if stats is not None:
        stats["hit"] = len(fresh)
        stats["computed"] = len(rows)
        stats["params_fp"] = params_fp
        stats["cached_at"] = (
            max((c.computed_at.isoformat() for c in cached.values()), default=None)
            if cached
            else None
        )
    by_symbol = {r.symbol: r for r in [*fresh, *rows]}
    return _rows_to_frame([by_symbol[s] for s in symbols if s in by_symbol], freq=freq)

