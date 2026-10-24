"""基本面/行业端点：估值与财务刷新、行业板块行情、行业轮动分析。"""

from __future__ import annotations

import logging

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_io
from mqt.data.fundamental import (
    board_status,
    refresh_all_boards,
    refresh_board,
    refresh_financial,
    refresh_valuation,
)
from mqt.db.models import BoardBar
from mqt.db.session import get_request_session

logger = logging.getLogger(__name__)
router = APIRouter()


class SymbolRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)


class BoardRequest(BaseModel):
    board: str = Field(min_length=1, max_length=32)
    start: str = "20200101"


@router.post("/fundamentals/refresh", response_model=response.FundamentalsRefresh, response_model_exclude_unset=True)
async def refresh_fundamentals(
    req: SymbolRequest, db: Session = Depends(get_request_session)
) -> dict[str, object]:
    return await run_io(_refresh_fundamentals, db, req)


def _refresh_fundamentals(db: Session, req: SymbolRequest) -> dict[str, object]:
    try:
        valuation = refresh_valuation(db, req.symbol)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"估值: {exc}") from exc
    financial: dict[str, object] | None = None
    try:
        financial = refresh_financial(db, req.symbol)
    except RuntimeError as exc:
        logger.warning("财务刷新失败 %s: %s", req.symbol, exc)
    return {"symbol": req.symbol, "valuation": valuation, "financial": financial}


@router.get("/boards", response_model=response.BoardsResponse, response_model_exclude_unset=True)
def boards(db: Session = Depends(get_request_session)) -> dict[str, object]:
    rows = board_status(db)
    return {"count": len(rows), "boards": rows}


@router.post("/boards/refresh", response_model=response.BoardsRefresh, response_model_exclude_unset=True)
async def refresh_boards(db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_io(refresh_all_boards, db)


@router.post("/boards/refresh_one", response_model=response.BoardRefresh, response_model_exclude_unset=True)
async def refresh_one_board(req: BoardRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_io(refresh_board, db, req.board, start=req.start)


@router.get("/boards/bars", response_model=response.BoardBars, response_model_exclude_unset=True)
def board_bars(
    board: str,
    limit: int = 2000,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    rows = db.scalars(
        select(BoardBar).where(BoardBar.symbol == board).order_by(BoardBar.date.asc())
    ).all()
    if not rows:
        raise HTTPException(status_code=404, detail=f"无 {board} 板块行情，请先刷新行业板块")
    bars = [r.to_dict() for r in rows]
    if limit and len(bars) > limit:
        bars = bars[-limit:]
    return {"board": board, "count": len(bars), "bars": bars}


class RotationRequest(BaseModel):
    horizon: int = Field(default=20, ge=5, le=120)


@router.post("/research/sector-rotation", response_model=response.RotationResponse, response_model_exclude_unset=True)
async def sector_rotation(req: RotationRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    """行业轮动：各板块动量 / 反转 / 相对强度（vs 沪深300）排名。"""
    return await run_io(_sector_rotation, db, req)


def _sector_rotation(db: Session, req: RotationRequest) -> dict[str, object]:
    from mqt.data.warehouse import get_bars

    rows = db.scalars(select(BoardBar.symbol).distinct()).all()
    if not rows:
        raise HTTPException(status_code=404, detail="无行业板块数据，请先 POST /boards/refresh")

    bench_bars = get_bars(db, "000300", limit=3000)
    if not bench_bars:
        raise HTTPException(status_code=404, detail="无沪深300 数据，请先刷新基准")
    bench = pd.Series(
        [float(b["close"]) for b in bench_bars],
        index=pd.to_datetime([b["date"] for b in bench_bars]),
    ).sort_index()

    n = req.horizon
    results: list[dict[str, object]] = []
    for board in rows:
        bars = db.scalars(
            select(BoardBar).where(BoardBar.symbol == board).order_by(BoardBar.date.asc())
        ).all()
        if len(bars) < n + 5:
            continue
        close = pd.Series(
            [float(b.close) for b in bars], index=pd.to_datetime([b.date for b in bars])
        )
        momentum = float(close.iloc[-1] / close.iloc[-1 - n] - 1)
        reversal = float(close.iloc[-1 - n] / close.iloc[-1] - 1)
        bench_aligned = bench.loc[bench.index >= close.index[0]]
        bench_base = float(bench_aligned.iloc[0])
        bench_last = float(bench_aligned.iloc[-1])
        rel_strength = float((close.iloc[-1] / close.iloc[0]) / (bench_last / bench_base) - 1)
        results.append(
            {
                "board": board,
                "momentum": round(momentum, 4),
                "reversal": round(reversal, 4),
                "rel_strength": round(rel_strength, 4),
                "close": round(float(close.iloc[-1]), 2),
                "last_date": close.index[-1].strftime("%Y-%m-%d"),
            }
        )
    results.sort(key=lambda r: r["momentum"], reverse=True)
    return {
        "horizon": n,
        "count": len(results),
        "as_of": results[0]["last_date"] if results else None,
        "ranking": results,
    }
