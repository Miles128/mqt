"""数据仓库端点：K线查询、手动刷新、仓库状态。"""

from __future__ import annotations

import logging
from datetime import date as date_type

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.data.warehouse import (
    get_bars,
    refill_symbol,
    symbol_status,
    warehouse_status,
)
from mqt.db.session import get_session

logger = logging.getLogger(__name__)
router = APIRouter()


class RefreshRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    start: str = "19900101"


@router.get("/bars")
def bars(
    symbol: str,
    start: date_type | None = None,
    end: date_type | None = None,
    limit: int = 2000,
    db: Session = Depends(get_session),
) -> dict[str, object]:
    rows = get_bars(db, symbol, start=start, end=end, limit=limit)
    if not rows:
        raise HTTPException(
            status_code=404, detail=f"仓库无 {symbol} 日线，请先 POST /bars/refresh"
        )
    return {"symbol": symbol, "count": len(rows), "bars": rows}


@router.post("/bars/refresh")
def refresh(req: RefreshRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    try:
        result = refill_symbol(db, req.symbol, start=req.start)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return result


@router.get("/bars/status")
def status(db: Session = Depends(get_session)) -> dict[str, object]:
    rows = warehouse_status(db)
    return {"symbols": len(rows), "warehouse": rows}


@router.get("/bars/status/{symbol}")
def single_status(symbol: str, db: Session = Depends(get_session)) -> dict[str, object]:
    row = symbol_status(db, symbol)
    if row is None:
        raise HTTPException(status_code=404, detail=f"仓库无 {symbol}")
    return row
