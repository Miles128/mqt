"""扫描器 / 组合优化 / 模拟盘 API。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.config import DATA_START
from mqt.data.warehouse import get_bars
from mqt.db.session import get_request_session
from mqt.research.factor_service import get_cross_panel, resolve_factors, universe_symbols
from mqt.research.ic_report import _as_wide
from mqt.research.learned_factors import attach_learned, list_learned, panel_from_learned
from mqt.research.paper import get_or_create_account, rebalance, settle
from mqt.research.portfolio import optimize_portfolio
from mqt.research.screener import screen_snapshot

router = APIRouter()


class ScreenCondition(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    op: Literal["gt", "lt", "top_n", "bottom_n"]
    value: float | None = None
    n: int | None = Field(default=None, ge=1, le=500)


class ScreenRequest(BaseModel):
    conditions: list[ScreenCondition] = Field(min_length=1, max_length=3)
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    refresh: bool = False
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)


def _build_screen_panel(db: Session, req: ScreenRequest):
    keys = [c.key for c in req.conditions]
    learned = {r.key for r in list_learned(db)}
    formula = [k for k in keys if k not in learned]
    learned_keys = [k for k in keys if k in learned]
    unknown_learned = [k for k in learned_keys if k not in learned]
    if unknown_learned:
        raise ValueError(f"未知学习因子: {unknown_learned}")
    panel = None
    cache: dict[str, object] = {}
    if formula:
        factors, missing = resolve_factors(db, formula)
        if missing:
            raise ValueError(f"未知因子: {missing}")
        symbols = universe_symbols(db, req.max_stocks, req.symbols)
        raw = get_cross_panel(
            db,
            symbols,
            factors,
            start=req.start,
            horizon=req.horizon,
            refresh=req.refresh,
            stats=cache,
            fundamental_cols=tuple(req.fundamental_cols),
        )
        if raw is None or raw.empty:
            raise ValueError("面板为空：请先下载全市场日线数据")
        panel = _as_wide(raw, formula)
        panel["date"] = panel["date"].astype(str).str.slice(0, 10)
        if learned_keys:
            panel = attach_learned(db, panel, learned_keys)
    else:
        panel = panel_from_learned(db, learned_keys)
        cache = {"hit": 0, "computed": 0, "params_fp": "", "cached_at": None}
    return panel, cache


@router.post("/screener/run", response_model=response.ScreenResult, response_model_exclude_unset=True)
async def run_screener(req: ScreenRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_run_screener, db, req)


def _run_screener(db: Session, req: ScreenRequest) -> dict[str, object]:
    panel, cache = _build_screen_panel(db, req)
    snap = screen_snapshot(panel, [c.model_dump() for c in req.conditions])
    show_cols = ["symbol", "date", *[c.key for c in req.conditions]]
    rows = snap[[c for c in show_cols if c in snap.columns]].to_dict(orient="records")
    for row in rows:
        for k, v in list(row.items()):
            if hasattr(v, "item"):
                row[k] = v.item()
    return {
        "as_of": snap.attrs.get("as_of"),
        "count": len(rows),
        "rows": rows,
        "cache": cache,
    }


class PortfolioRequest(BaseModel):
    symbols: list[str] = Field(min_length=2, max_length=80)
    method: Literal["equal", "inverse_volatility", "risk_parity", "max_sharpe", "frontier"] = "equal"
    max_weight: float = Field(default=0.25, ge=0.05, le=1.0)
    lookback: int = Field(default=250, ge=40, le=2000)


@router.post("/portfolio/optimize", response_model=response.PortfolioResult, response_model_exclude_unset=True)
async def portfolio_optimize(req: PortfolioRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_portfolio_optimize, db, req)


def _portfolio_optimize(db: Session, req: PortfolioRequest) -> dict[str, object]:
    import pandas as pd

    closes: dict[str, pd.Series] = {}
    for symbol in req.symbols:
        bars = get_bars(db, symbol, limit=req.lookback)
        if len(bars) < 40:
            continue
        series = pd.Series(
            [float(b["close"]) for b in bars],
            index=pd.to_datetime([b["date"] for b in bars]),
            name=symbol,
        )
        closes[symbol] = series
    return optimize_portfolio(closes, method=req.method, max_weight=req.max_weight)


@router.get("/paper", response_model=response.PaperState, response_model_exclude_unset=True)
def paper_state(db: Session = Depends(get_request_session)) -> dict[str, object]:
    get_or_create_account(db)
    return settle(db)


class PaperRebalanceRequest(BaseModel):
    weights: dict[str, float]
    as_of: date | None = None


@router.post("/paper/rebalance", response_model=response.PaperState, response_model_exclude_unset=True)
def paper_rebalance(req: PaperRebalanceRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return rebalance(db, req.weights, as_of=req.as_of)


@router.post("/paper/settle", response_model=response.PaperState, response_model_exclude_unset=True)
def paper_settle(db: Session = Depends(get_request_session)) -> dict[str, object]:
    return settle(db)
