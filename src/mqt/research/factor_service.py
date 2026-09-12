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

from mqt.data.fundamental import enrich_fundamental_columns
from mqt.data.warehouse import get_bars
from mqt.db.models import UniverseStock
from mqt.expressions.engine import FactorDef
from mqt.expressions.registry import all_factor_defs
from mqt.research.cross_section import build_panel_cached


def get_symbol_panel(db: Session, symbol: str, limit: int = 5000) -> pd.DataFrame:
    """单股面板：qfq bars + 估值/财务列（fundamental 列需存在，缺失时原样返回）。"""
    bars = get_bars(db, symbol, limit=limit)
    if not bars:
        return pd.DataFrame()
    df = pd.DataFrame(bars)
    df["date"] = pd.to_datetime(df["date"])
    df["symbol"] = symbol
    return enrich_fundamental_columns(db, df, symbol)


def universe_symbols(
    db: Session,
    max_stocks: int,
    symbols: list[str] | None,
    market: str = "A",
) -> list[str]:
    """挖掘标的集合：显式列表优先，否则按市场 + 代码序取前 max_stocks。

    默认只要 A 股，避免港股混进已验证的 A 股研究池。
    """
    if symbols:
        return symbols
    return [
        s.symbol
        for s in db.scalars(
            select(UniverseStock)
            .where(UniverseStock.market == market)
            .order_by(UniverseStock.symbol)
            .limit(max_stocks)
        )
    ]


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
    start: str = "20230101",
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
        workers=workers,
        refresh=refresh,
        stats=stats,
        fundamental_cols=fundamental_cols,
        freq=freq,
    )
