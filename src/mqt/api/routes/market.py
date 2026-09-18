"""全市场端点：股票池刷新、全量日线下载任务、任务进度。"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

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
from mqt.db.session import get_session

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


@router.post("/market/universe/refresh")
def refresh(
    req: UniverseRefreshRequest | None = None,
    db: Session = Depends(get_session),
) -> dict[str, object]:
    try:
        return refresh_universe(db, market=(req.market if req is not None else "A"))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/market/status")
def status(db: Session = Depends(get_session)) -> dict[str, object]:
    payload = universe_status(db)
    payload["task"] = current_task(db)
    payload["auto_sync"] = auto_sync_status()
    return payload


@router.post("/market/download")
def download(req: DownloadRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    try:
        task = start_market_download(
            db,
            symbols=req.symbols,
            workers=req.workers,
            mode=req.mode,
            start=req.start,
            market=req.market,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task": task.to_dict()}


@router.post("/market/download/valuation")
def download_valuation(req: DownloadRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    try:
        task = start_valuation_download(db, workers=req.workers)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"task": task.to_dict()}


@router.post("/market/download/financial")
def download_financial(req: DownloadRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    try:
        task = start_financial_download(db, start_year=int(req.start[:4]))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"task": task.to_dict()}


@router.post("/market/download/lhb")
def download_lhb(req: DownloadRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    try:
        task = start_lhb_download(db, workers=min(req.workers, 3), start=req.start)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"task": task.to_dict()}


@router.get("/market/task")
def task_status(db: Session = Depends(get_session)) -> dict[str, object]:
    return {"task": current_task(db)}
