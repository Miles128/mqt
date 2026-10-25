"""因子服务层：研究/挖掘路由的统一取数入口。

- get_symbol_panel：单股面板（qfq bars + 估值/财务列）
- universe_symbols：全市场股票列表（或显式指定）
- resolve_factors：因子定义解析（按 key 过滤 + 未知 key 校验）
- get_cross_panel：全市场截面面板（带持久化缓存）
"""

from __future__ import annotations

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.config import DATA_START
from mqt.data.fundamental import enrich_fundamental_columns
from mqt.data.warehouse import get_bars
from mqt.db.models import UniverseStock, ValuationBar
from mqt.expressions.engine import FactorDef
from mqt.expressions.registry import all_factor_defs
from mqt.research.cross_section import build_panel_cached
from mqt.research.tradable import is_st_name, stride_sample


def get_symbol_panel(db: Session, symbol: str, limit: int = 5000) -> pd.DataFrame:
    """单股面板：qfq bars + 估值/财务列（fundamental 列需存在，缺失时原样返回）。"""
    bars = get_bars(db, symbol, limit=limit)
    if not bars:
        return pd.DataFrame()
    df = pd.DataFrame(bars)
    df["date"] = pd.to_datetime(df["date"])
    df["symbol"] = symbol
    return enrich_fundamental_columns(db, df, symbol)


_BSE_PREFIXES = ("4", "8", "920")


def is_main_board_a(symbol: str) -> bool:
    """研究池是否属于沪深 A 股：排除北交所/新三板（4/8/920 段）。

    北交所 30% 涨跌幅、50 万投资者门槛、极低流动性，且 920 段历史由新三板
    代码迁移而来；混进全市场截面会放大单期收益（简报 15.2：30 只组合里
    12% 仓位落在北交所，单月超额被一只票抬到 +21pp）。
    """
    return not str(symbol).startswith(_BSE_PREFIXES)


def select_research_universe(
    stocks: list[tuple[str, str]],
    max_stocks: int,
    market_values: dict[str, float] | None = None,
) -> list[str]:
    """剔 ST 与北交所后按市值分层（无市值则等距）抽样，避免代码序截断偏深市。"""
    live = [
        (sym, name)
        for sym, name in stocks
        if is_main_board_a(sym) and not is_st_name(name)
    ]
    if len(live) <= max_stocks:
        return [sym for sym, _ in live]
    if market_values:
        valued = [(sym, market_values[sym]) for sym, _ in live if sym in market_values]
        if len(valued) >= max_stocks:
            return _stratify_by_value(valued, max_stocks)
    return stride_sample([sym for sym, _ in live], max_stocks)


def _stratify_by_value(pairs: list[tuple[str, float]], n: int) -> list[str]:
    ordered = sorted(pairs, key=lambda item: item[1])
    buckets = 5
    per = max(1, n // buckets)
    picked: list[str] = []
    size = len(ordered)
    for b in range(buckets):
        lo = int(b * size / buckets)
        hi = int((b + 1) * size / buckets)
        chunk = [sym for sym, _ in ordered[lo:hi]]
        take = per if b < buckets - 1 else n - len(picked)
        picked.extend(stride_sample(chunk, min(take, len(chunk))))
    return picked[:n]


def _latest_market_values(db: Session, symbols: list[str]) -> dict[str, float]:
    from sqlalchemy import func

    if not symbols:
        return {}
    latest = (
        select(ValuationBar.symbol, func.max(ValuationBar.date).label("d"))
        .where(ValuationBar.symbol.in_(symbols))
        .group_by(ValuationBar.symbol)
        .subquery()
    )
    rows = db.execute(
        select(ValuationBar.symbol, ValuationBar.circ_mv, ValuationBar.total_mv)
        .join(
            latest,
            (ValuationBar.symbol == latest.c.symbol) & (ValuationBar.date == latest.c.d),
        )
    ).all()
    out: dict[str, float] = {}
    for symbol, circ, total in rows:
        value = circ if circ is not None else total
        if value is not None and value == value and float(value) > 0:
            out[str(symbol)] = float(value)
    return out


def universe_symbols(
    db: Session,
    max_stocks: int,
    symbols: list[str] | None,
    market: str = "A",
) -> list[str]:
    """挖掘标的集合：显式列表优先，否则按市场剔 ST 后市值分层 / 等距抽样。

    默认只要 A 股，避免港股混进已验证的 A 股研究池。
    """
    if symbols:
        named = {
            s.symbol: s.name
            for s in db.scalars(select(UniverseStock).where(UniverseStock.symbol.in_(symbols)))
        }
        return select_research_universe(
            [(sym, named.get(sym, "")) for sym in symbols],
            max_stocks=len(symbols),
        )
    rows = list(
        db.scalars(select(UniverseStock).where(UniverseStock.market == market))
    )
    stocks = [(s.symbol, s.name) for s in rows]
    mv = _latest_market_values(db, [s for s, _ in stocks]) if market == "A" else {}
    return select_research_universe(stocks, max_stocks, mv)



def resolve_factors(
    db: Session, keys: list[str] | None = None
) -> tuple[list[FactorDef], list[str]]:
    """按 key 解析因子定义。

    keys=None → 全部内置因子；否则返回 (命中列表, 未知 key 列表)，
    未知 key 非空时调用方应直接报错（避免部分计算）。
    """
    defs = all_factor_defs(db)
    if keys is None:
        return defs, []
    known = {f.key for f in defs}
    missing = [k for k in keys if k not in known]
    if missing:
        return [], missing
    return [f for f in defs if f.key in keys], []


def get_cross_panel(
    db: Session,
    symbols: list[str],
    factors: list[FactorDef],
    *,
    start: str = DATA_START,
    horizon: int = 20,
    workers: int = 1,
    refresh: bool = False,
    stats: dict[str, object] | None = None,
    fundamental_cols: tuple[str, ...] = (),
    freq: str = "M",
) -> pd.DataFrame | None:
    """全市场截面面板：命中缓存秒回，数据更新自动增量重算。

    stats（可选 dict）回传缓存状态：hit/computed/params_fp/cached_at。
    fundamental_cols：合并基本面列（估值日频 + 财务季频公告日对齐）。
    """
    return build_panel_cached(
        symbols,
        factors,
        start=start,
        horizon=horizon,
        max_stocks=len(symbols),
        workers=workers,
        refresh=refresh,
        stats=stats,
        fundamental_cols=fundamental_cols,
        freq=freq,
    )
