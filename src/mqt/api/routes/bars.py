"""数据仓库端点：K线查询、手动刷新、仓库状态。"""

from __future__ import annotations

import logging
from datetime import date as date_type

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api.execution import run_io
from mqt.data.warehouse import (
    get_bars,
    refill_symbol,
    symbol_status,
    warehouse_status,
)
from mqt.db.session import get_request_session

logger = logging.getLogger(__name__)
router = APIRouter()


class RefreshRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    start: str = "19900101"


class BarOut(BaseModel):
    symbol: str
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None
    change_pct: float | None = None
    adjust: str
    source: str


class BarsOut(BaseModel):
    symbol: str
    count: int
    bars: list[BarOut]


class SymbolStatusOut(BaseModel):
    symbol: str
    name: str = ""
    first_date: str
    last_date: str
    bar_count: int


class WarehouseStatusOut(BaseModel):
    symbols: int
    warehouse: list[SymbolStatusOut]


@router.get("/bars", response_model=BarsOut)
def bars(
    symbol: str,
    start: date_type | None = None,
    end: date_type | None = None,
    limit: int = 2000,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    rows = get_bars(db, symbol, start=start, end=end, limit=limit)
    if not rows:
        raise HTTPException(
            status_code=404, detail=f"仓库无 {symbol} 日线，请先 POST /bars/refresh"
        )
    return {"symbol": symbol, "count": len(rows), "bars": rows}


class BarsRefreshOut(BaseModel):
    symbol: str
    downloaded: int
    inserted: int
    status: SymbolStatusOut | None


@router.post("/bars/refresh", response_model=BarsRefreshOut)
async def refresh(req: RefreshRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_io(refill_symbol, db, req.symbol, start=req.start)


@router.get("/bars/status", response_model=WarehouseStatusOut)
def status(db: Session = Depends(get_request_session)) -> dict[str, object]:
    rows = warehouse_status(db)
    return {"symbols": len(rows), "warehouse": rows}


@router.get("/bars/status/{symbol}", response_model=SymbolStatusOut)
def single_status(symbol: str, db: Session = Depends(get_request_session)) -> dict[str, object]:
    row = symbol_status(db, symbol)
    if row is None:
        raise HTTPException(status_code=404, detail=f"仓库无 {symbol}")
    return row
