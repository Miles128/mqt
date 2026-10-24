"""全市场端点：股票池刷新、全量日线下载任务、任务进度。"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_io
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
async def refresh(
    req: UniverseRefreshRequest | None = None,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    market = req.market if req is not None else "A"
    return await run_io(refresh_universe, db, market=market)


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


@router.post("/market/task/{task_id}/cancel", response_model=response.TaskCancelResponse)
def cancel_market_task(task_id: int, db: Session = Depends(get_request_session)) -> dict[str, object]:
    """取消下载任务：进程池 worker 在下一个完成事件处停止派发。"""
    from mqt.db.models import MarketTask
    from mqt.tasks import cancel_task

    task = db.get(MarketTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    if task.status in ("done", "failed", "cancelled"):
        return {"task_id": task_id, "status": task.status, "message": task.message}
    if not cancel_task(task_id, queue_name="download"):
        raise HTTPException(status_code=409, detail="任务不在本进程运行，无法取消")
    db.expire_all()
    row = db.get(MarketTask, task_id)
    return {
        "task_id": task_id,
        "status": row.status if row else "cancelled",
        "message": row.message if row else "",
    }


def _load_market_task(task_id: int) -> dict[str, object] | None:
    from mqt.db.models import MarketTask
    from mqt.db.session import SessionLocal

    with SessionLocal() as session:
        task = session.get(MarketTask, task_id)
        return task.to_dict() if task is not None else None


@router.get("/market/task/{task_id}/events", include_in_schema=False)
def market_task_events(task_id: int):
    """下载任务进度 SSE（事件名 task，data 为 MarketTaskInfo JSON）。"""
    if _load_market_task(task_id) is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    from mqt.api.sse import task_event_stream

    return task_event_stream(lambda: _load_market_task(task_id))
