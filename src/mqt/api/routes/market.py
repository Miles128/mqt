"""全市场端点：股票池刷新、全量日线下载任务、任务进度。"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.config import DATA_START
from mqt.data.auto_sync import auto_sync_status
from mqt.data.universe import (
    current_task,
    refresh_universe,
    start_financial_download,
    start_lhb_download,
    start_market_download,
    start_valuation_download,
    universe_status,
)
from mqt.db.session import get_request_session

logger = logging.getLogger(__name__)
router = APIRouter()


class DownloadRequest(BaseModel):
    symbols: list[str] | None = None
    workers: int = Field(default=6, ge=1, le=12)
    mode: str = Field(default="missing", pattern=r"^(missing|update)$")
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    market: Literal["A", "HK"] = Field(default="A")


class UniverseRefreshRequest(BaseModel):
    market: Literal["A", "HK"] = Field(default="A")


@router.post("/market/universe/refresh", response_model=response.UniverseRefresh, response_model_exclude_unset=True)
def refresh(
    req: UniverseRefreshRequest | None = None,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    return refresh_universe(db, market=(req.market if req is not None else "A"))


@router.get("/market/status", response_model=response.MarketStatus, response_model_exclude_unset=True)
def status(db: Session = Depends(get_request_session)) -> dict[str, object]:
    payload = universe_status(db)
    payload["task"] = current_task(db)
    payload["auto_sync"] = auto_sync_status()
    return payload


@router.post("/market/download", response_model=response.MarketTaskResponse, response_model_exclude_unset=True)
def download(req: DownloadRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    task = start_market_download(
        db,
        symbols=req.symbols,
        workers=req.workers,
        mode=req.mode,
        start=req.start,
        market=req.market,
    )
    return {"task": task.to_dict()}


@router.post("/market/download/valuation", response_model=response.MarketTaskResponse, response_model_exclude_unset=True)
def download_valuation(req: DownloadRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    task = start_valuation_download(db, workers=req.workers)
    return {"task": task.to_dict()}


@router.post("/market/download/financial", response_model=response.MarketTaskResponse, response_model_exclude_unset=True)
def download_financial(req: DownloadRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    task = start_financial_download(db, start_year=int(req.start[:4]))
    return {"task": task.to_dict()}


@router.post("/market/download/lhb", response_model=response.MarketTaskResponse, response_model_exclude_unset=True)
def download_lhb(req: DownloadRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    task = start_lhb_download(db, workers=min(req.workers, 3), start=req.start)
    return {"task": task.to_dict()}


@router.get("/market/task", response_model=response.MarketTaskResponse, response_model_exclude_unset=True)
def task_status(db: Session = Depends(get_request_session)) -> dict[str, object]:
    return {"task": current_task(db)}
